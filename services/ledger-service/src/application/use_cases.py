"""Casos de uso de cuentas (AccountService).

RESPONSABILIDAD (capa: application)
Crear, consultar, acreditar y debitar cuentas. No conoce HTTP ni SQL.

POO / SOLID
- D (inyección de dependencias): recibe AccountReader y AccountWriter por el
  constructor y no importa nada de infrastructure.
- I: declara solo las capacidades que usa, mediante dos protocolos pequeños.
- S: orquesta; las reglas viven en Account y Money.
- Composición: el servicio "tiene" repositorios, no hereda de ellos.

EN LA ENTREVISTA
"Lo testeo sin framework ni base de datos inyectando el repositorio en memoria, y
cambiar PostgreSQL por otra tecnología no toca esta capa".
Contrato de transacción: el servicio NO abre ni confirma transacciones. Quien lo
invoca debe envolver cada llamada en "async with session_factory.begin()" (así lo
hace provide_session en api/main.py). Un worker que use session_factory() a secas
nunca haría commit: las escrituras se perderían al cerrar la sesión y el bloqueo
FOR UPDATE no tendría una transacción explícita que lo delimite.
Idempotencia: credit/debit aceptan un reference_id opcional. Con reference_id, un
reintento idéntico devuelve la cuenta sin volver a mover el saldo; si cambian
cuenta, tipo o monto se lanza IdempotencyConflictError. Sin reference_id no hay
deduplicación (compatibilidad). Límite: no hay historial de movimientos sin
reference_id.
"""

from uuid import UUID, uuid4

from src.domain.entities import Account
from src.domain.exceptions import AccountNotFoundError, IdempotencyConflictError
from src.domain.operations import LedgerOperation, OperationType
from src.domain.repositories import AccountReader, AccountWriter
from src.domain.value_objects import Money


class AccountService:
    """Orquesta los casos de uso; depende solo de los protocolos de repositorio.

    Invocarlo siempre dentro de una transacción abierta por quien lo llama
    (session_factory.begin()); el servicio no hace commit ni rollback.
    """

    # Normalmente reader y writer son el mismo objeto; separarlos en la firma deja
    # explícito qué capacidad usa cada operación (ISP).
    def __init__(self, reader: AccountReader, writer: AccountWriter) -> None:
        self._reader = reader
        self._writer = writer

    async def create_account(self, currency: str) -> Account:
        # El ID (UUID v4) se genera en la aplicación: se conoce antes de guardar y no
        # depende de una secuencia de la base.
        account = Account(account_id=str(uuid4()), currency=currency)
        await self._writer.save(account)
        return account

    async def get_account(self, account_id: str) -> Account:
        return await self._load(account_id)

    # Centraliza el "no encontrado": se lanza un error de negocio en vez de propagar
    # None y obligar a cada consumidor a comprobarlo.
    async def _load(self, account_id: str, for_update: bool = False) -> Account:
        account = await self._reader.get_by_id(account_id, for_update=for_update)
        if account is None:
            raise AccountNotFoundError(f"Account {account_id} not found")
        return account

    # Patrón leer-modificar-escribir. for_update=True es esencial: sin bloqueo, dos
    # requests simultáneos leerían el mismo saldo y una escritura pisaría a la otra
    # (lost update). El servicio no hace commit: la transacción la controla quien lo
    # invoca.
    async def credit_account(
        self, account_id: str, amount: Money, reference_id: UUID | None = None
    ) -> Account:
        return await self._apply(account_id, amount, OperationType.CREDIT, reference_id)

    async def debit_account(
        self, account_id: str, amount: Money, reference_id: UUID | None = None
    ) -> Account:
        return await self._apply(account_id, amount, OperationType.DEBIT, reference_id)

    async def _apply(
        self,
        account_id: str,
        amount: Money,
        operation_type: OperationType,
        reference_id: UUID | None,
    ) -> Account:
        # Se bloquea la cuenta ANTES de consultar la operación: dos reintentos
        # simultáneos sobre la misma cuenta se serializan y el segundo ya ve la
        # operación del primero. Limitación: dos requests con el mismo reference_id
        # sobre cuentas distintas chocan en el UNIQUE de la base (error 500, sin
        # efectos parciales por el rollback), no en este chequeo.
        account = await self._load(account_id, for_update=True)
        operation = (
            None
            if reference_id is None
            else LedgerOperation(reference_id, account_id, operation_type, amount.amount)
        )
        if operation is not None:
            existing = await self._reader.get_operation(operation.reference_id)
            if existing is not None:
                # La moneda no se guarda en la operación: se valida contra la cuenta.
                if not existing.matches(operation) or account.currency != amount.currency:
                    raise IdempotencyConflictError(
                        f"reference_id {operation.reference_id} was already used "
                        "with different parameters"
                    )
                return account  # reintento idéntico: no se toca el saldo
        if operation_type is OperationType.CREDIT:
            account.credit(amount)
        else:
            account.debit(amount)
        await self._writer.save(account)
        if operation is not None:
            await self._writer.record_operation(operation)
        return account
