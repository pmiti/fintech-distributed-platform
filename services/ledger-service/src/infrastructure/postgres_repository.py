"""Implementación PostgreSQL del repositorio de cuentas.

RESPONSABILIDAD (capa: infrastructure)
Cargar y guardar Account en PostgreSQL, y registrar/consultar los movimientos
(ledger_operations) usados para la idempotencia por reference_id.

POO / SOLID
- Protocol sin herencia: la clase no hereda de AccountRepository, pero sus firmas
  coinciden y eso basta para cumplir el contrato.
- L: AccountService puede usar esta clase o InMemoryAccountRepository sin cambios.
- D: este detalle depende de las abstracciones y entidades del dominio.
- S: solo persistencia. Los límites del monto (escala y tope) los garantiza
  Money en el dominio, así que todo Account que llega aquí ya cabe en la columna.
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
- El lock NO da idempotencia por sí solo: para eso el caso de uso consulta
  ledger_operations (UNIQUE sobre reference_id) tras bloquear la cuenta, en la misma
  transacción. Si dos requests con el mismo reference_id llegan a cuentas distintas,
  bloquean filas distintas y ninguno ve la operación del otro: el UNIQUE rechaza el
  segundo INSERT. record_operation traduce ese IntegrityError a
  IdempotencyConflictError (409) y la transacción se revierte entera, sin efectos
  parciales. Solo se traduce el UNIQUE de reference_id: cualquier otra violación
  (clave foránea, CHECK) sigue siendo un error inesperado (500) para no ocultar bugs.
"""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.domain.entities import Account
from src.domain.exceptions import IdempotencyConflictError
from src.domain.operations import LedgerOperation, OperationType
from src.domain.value_objects import Money
from src.infrastructure.models import AccountModel, LedgerOperationModel

# Nombre del índice único sobre reference_id (convención de nombres de models.py).
REFERENCE_ID_UNIQUE = "ix_ledger_operations_reference_id"


class PostgresAccountRepository:
    """Cumple AccountRepository.

    Nunca hace commit: la transacción es de quien lo invoca. Así el bloqueo tomado
    con get_by_id(for_update=True) dura hasta que termina todo el caso de uso.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, account_id: str, for_update: bool = False) -> Account | None:
        # select() + await session.execute() es el estilo 2.0; el id va como parámetro
        # vinculado, lo que protege contra inyección SQL.
        statement = select(AccountModel).where(AccountModel.id == account_id)
        if for_update:
            # with_for_update() agrega FOR UPDATE al SELECT.
            # populate_existing: tras obtener el lock, sobrescribe la copia vieja
            # que pudiera estar en el identity map de la sesión con la fila actual.
            statement = statement.with_for_update().execution_options(populate_existing=True)
        model = (await self._session.execute(statement)).scalar_one_or_none()
        return None if model is None else self._to_entity(model)

    async def save(self, account: Account) -> None:
        """Inserta o actualiza. Para evitar lost updates, cargar antes con for_update."""
        # merge() decide entre INSERT y UPDATE según la clave primaria.
        await self._session.merge(self._to_model(account))
        await self._session.flush()  # envía el SQL ya, sin commit: los errores saltan aquí

    async def get_operation(self, reference_id: UUID) -> LedgerOperation | None:
        statement = select(LedgerOperationModel).where(
            LedgerOperationModel.reference_id == reference_id
        )
        model = (await self._session.execute(statement)).scalar_one_or_none()
        if model is None:
            return None
        return LedgerOperation(
            reference_id=model.reference_id,
            account_id=model.account_id,
            operation_type=OperationType(model.operation_type),
            amount=model.amount,
        )

    async def record_operation(self, operation: LedgerOperation) -> None:
        # add() + flush(): INSERT en la misma transacción que el UPDATE del saldo;
        # ambos se confirman o se revierten juntos.
        self._session.add(
            LedgerOperationModel(
                reference_id=operation.reference_id,
                account_id=operation.account_id,
                operation_type=operation.operation_type.value,
                amount=operation.amount,
            )
        )
        try:
            await self._session.flush()
        except IntegrityError as error:
            # El mensaje de Postgres incluye el nombre de la restricción violada.
            if REFERENCE_ID_UNIQUE not in str(error.orig):
                raise
            # Otro request registró este reference_id entre nuestro chequeo y el
            # INSERT. Se levanta el error de dominio; quien controla la transacción
            # (provide_session) hace el rollback del saldo.
            raise IdempotencyConflictError(
                f"reference_id {operation.reference_id} was already used with different parameters"
            ) from error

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
