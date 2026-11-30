"""Implementación PostgreSQL del repositorio de cuentas.

RESPONSABILIDAD (capa: infrastructure)
Cargar y guardar Account en PostgreSQL, traduciendo entre modelo ORM y entidad.

POO / SOLID
- Protocol sin herencia: la clase no hereda de AccountRepository, pero sus firmas
  coinciden y eso basta para cumplir el contrato.
- L: AccountService puede usar esta clase o InMemoryAccountRepository sin cambios.
- D: este detalle depende de las abstracciones y entidades del dominio.
- S: solo persistencia (más la protección de los límites de la columna).
- Patrón Repository + Data Mapper (_to_entity / _to_model).

EN LA ENTREVISTA (SELECT ... FOR UPDATE)
- Problema (lost update): saldo 100; dos requests leen 100, ambos validan y ambos
  escriben. Se entrega dinero dos veces y una escritura pisa a la otra. Validar en
  el dominio no basta: cada request valida contra un dato ya viejo. El CHECK
  balance >= 0 tampoco ayuda, porque cada UPDATE escribe un valor >= 0.
- Solución: FOR UPDATE bloquea la fila hasta COMMIT/ROLLBACK. El segundo request
  espera y, en READ COMMITTED (nivel por defecto), lee el saldo ya actualizado.
- Requisito: leer con lock y escribir en la MISMA transacción.
- Un SELECT normal no se bloquea (MVCC): consultar el saldo no usa lock.
- Alternativas: optimistic locking (columna version y reintentos; mejor con poca
  contención) o un UPDATE atómico "SET balance = balance - x WHERE balance >= x"
  (rápido, pero saca la regla del dominio). El pesimista es simple y correcto.
- Costo: serializa las operaciones de una misma cuenta; transacciones cortas.
- A futuro (transferencias entre 2 cuentas): bloquear siempre en el mismo orden
  (p. ej. por id) para evitar deadlocks.
- El lock NO da idempotencia: un débito reintentado se aplica dos veces.
"""

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.domain.entities import Account
from src.domain.exceptions import InvalidAmountError
from src.domain.value_objects import Money
from src.infrastructure.models import (
    BALANCE_PRECISION,
    BALANCE_SCALE,
    AccountModel,
)

# Límites derivados de NUMERIC(18, 2): mínima unidad 0.01 y tope 10^16.
_SMALLEST_UNIT = Decimal(1).scaleb(-BALANCE_SCALE)
_BALANCE_LIMIT = Decimal(1).scaleb(BALANCE_PRECISION - BALANCE_SCALE)  # límite excluido


class PostgresAccountRepository:
    """Cumple AccountRepository.

    Nunca hace commit: la transacción es de quien lo invoca. Así el bloqueo tomado
    con get_by_id(for_update=True) dura hasta que termina todo el caso de uso.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(
        self, account_id: str, for_update: bool = False
    ) -> Account | None:
        # select() + await session.execute() es el estilo 2.0; el id va como parámetro
        # vinculado, lo que protege contra inyección SQL.
        statement = select(AccountModel).where(AccountModel.id == account_id)
        if for_update:
            # with_for_update() agrega FOR UPDATE al SELECT.
            # populate_existing: tras obtener el lock, sobrescribe la copia vieja
            # que pudiera estar en el identity map de la sesión con la fila actual.
            statement = statement.with_for_update().execution_options(
                populate_existing=True
            )
        model = (await self._session.execute(statement)).scalar_one_or_none()
        return None if model is None else self._to_entity(model)

    async def save(self, account: Account) -> None:
        """Inserta o actualiza. Para evitar lost updates, cargar antes con for_update."""
        self._ensure_storable(account.balance)
        # merge() decide entre INSERT y UPDATE según la clave primaria.
        await self._session.merge(self._to_model(account))
        await self._session.flush()  # envía el SQL ya, sin commit: los errores saltan aquí

    @staticmethod
    def _ensure_storable(balance: Money) -> None:
        # PostgreSQL redondearía EN SILENCIO los decimales sobrantes, así que se
        # rechazan. También lo que no cabe en la columna (422 en vez de 500).
        if balance.amount >= _BALANCE_LIMIT:
            raise InvalidAmountError("Balance exceeds the maximum supported value")
        if balance.amount != balance.amount.quantize(_SMALLEST_UNIT):
            raise InvalidAmountError(
                f"Balance cannot have more than {BALANCE_SCALE} decimal places"
            )

    @staticmethod
    def _to_entity(model: AccountModel) -> Account:
        # restore() reconstruye la entidad sin exponer un setter de saldo.
        return Account.restore(
            account_id=model.id,
            balance=Money(model.balance, model.currency),
            active=model.is_active,
        )

    @staticmethod
    def _to_model(account: Account) -> AccountModel:
        return AccountModel(
            id=account.id,
            currency=account.currency,
            balance=account.balance.amount,
            is_active=account.is_active,
        )
