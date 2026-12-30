"""Fakes en memoria: repositorio, gateway del ledger, lock y publicador de eventos.

RESPONSABILIDAD (capa: infrastructure)
Implementar los contratos del dominio sin base de datos ni red, para tests
unitarios y desarrollo local.

POO / SOLID
- L: InMemoryPaymentRepository sustituye a un PaymentRepository y FakeLedgerGateway
  a un LedgerGateway sin cambiar los casos de uso.
- D: depende de las abstracciones y entidades del dominio.
- InMemoryPaymentEventPublisher guarda los eventos para que el test los inspeccione.
- Protocol sin herencia: cumplen los contratos solo por sus firmas (mypy lo verifica
  en las fixtures de los tests, que los anotan con el protocolo).

NOTAS
"Son fakes: implementaciones reales y simples, no mocks. Guardan y devuelven COPIAS
(vía Payment.restore), como una base real: un cambio que no pasa por save() no se
persiste, así que un test detecta un save() olvidado".
Límites honestos:
1. El repositorio no impone unicidad de la clave de idempotencia ni simula
   concurrencia; eso lo cubre PostgresPaymentRepository (UNIQUE en la base) y sus
   tests de integración.
2. FakeLedgerGateway no lleva saldos ni reglas del ledger real (fondos, cuentas
   inactivas) ni deduplica por reference_id: solo registra llamadas y falla cuando
   se le pide. Si un fallo debe ocurrir en la compensación se infiere así: un
   crédito a una cuenta que este fake ya debitó es una compensación (origen y
   destino de un pago siempre son distintos, y cada paso usa su propio reference_id).
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from src.domain.entities import Payment, PaymentStatus
from src.domain.events import PaymentEvent
from src.domain.exceptions import LedgerOperationError
from src.domain.value_objects import Money


class InMemoryPaymentRepository:
    """Cumple PaymentRepository sin heredar de él."""

    def __init__(self) -> None:
        self._payments: dict[UUID, Payment] = {}
        # Índice secundario clave de idempotencia -> id, para no recorrer todo.
        self._id_by_key: dict[str, UUID] = {}

    async def get_by_id(self, payment_id: UUID) -> Payment | None:
        stored = self._payments.get(payment_id)
        return None if stored is None else self._copy(stored)

    async def get_by_idempotency_key(self, idempotency_key: str) -> Payment | None:
        payment_id = self._id_by_key.get(idempotency_key)
        return None if payment_id is None else await self.get_by_id(payment_id)

    # Cumple PendingPaymentFinder: filtra y ordena en memoria, devuelve copias.
    async def list_pending_older_than(self, cutoff: datetime, limit: int) -> list[Payment]:
        pending = sorted(
            (
                payment
                for payment in self._payments.values()
                if payment.status is PaymentStatus.PENDING and payment.created_at < cutoff
            ),
            key=lambda payment: payment.created_at,
        )
        return [self._copy(payment) for payment in pending[:limit]]

    async def save(self, payment: Payment) -> None:
        self._payments[payment.id] = self._copy(payment)
        self._id_by_key[payment.idempotency_key] = payment.id

    # Copia vía restore(), igual que haría un repositorio real al leer una fila.
    # Money es inmutable, así que se puede compartir sin copiarlo.
    @staticmethod
    def _copy(payment: Payment) -> Payment:
        return Payment.restore(
            payment_id=payment.id,
            idempotency_key=payment.idempotency_key,
            source_account_id=payment.source_account_id,
            destination_account_id=payment.destination_account_id,
            amount=payment.amount,
            status=payment.status,
            failure_reason=payment.failure_reason,
            created_at=payment.created_at,
            updated_at=payment.updated_at,
        )


class InMemoryIdempotencyLock:
    """Cumple IdempotencyLock en memoria: sin vencimiento ni concurrencia entre procesos.

    `held` permite al test ver qué claves siguen tomadas; take() simula a otro request
    que ya tiene el lock.
    """

    def __init__(self) -> None:
        self.held: dict[str, str] = {}

    def take(self, key: str) -> None:
        self.held[key] = "other-request"

    async def acquire(self, key: str) -> str | None:
        if key in self.held:
            return None
        token = f"token-{len(self.held)}-{key}"
        self.held[key] = token
        return token

    async def release(self, key: str, token: str) -> None:
        if self.held.get(key) == token:
            del self.held[key]


class InMemoryPaymentEventPublisher:
    """Cumple PaymentEventPublisher: acumula los eventos; con fail=True lanza al publicar."""

    def __init__(self, fail: bool = False) -> None:
        self._fail = fail
        self.events: list[PaymentEvent] = []

    async def publish(self, event: PaymentEvent) -> None:
        if self._fail:
            raise RuntimeError("Publisher unavailable")
        self.events.append(event)


# frozen=True: un registro de llamada es un hecho histórico, no debe mutar.
@dataclass(frozen=True)
class LedgerCall:
    operation: str  # "debit" o "credit"
    account_id: UUID
    amount: Money
    reference_id: UUID


class FakeLedgerGateway:
    """Cumple LedgerGateway; registra cada llamada y falla según su configuración.

    Una llamada que falla también queda registrada en `calls`, para poder verificar
    que se intentó. Lanza LedgerOperationError, igual que un gateway real.
    """

    def __init__(
        self,
        fail_debit: bool = False,
        fail_credit: bool = False,
        fail_compensation: bool = False,
    ) -> None:
        self._fail_debit = fail_debit
        self._fail_credit = fail_credit
        self._fail_compensation = fail_compensation
        self.calls: list[LedgerCall] = []
        # Cuentas ya debitadas con éxito: sirve para reconocer una compensación (un
        # crédito de vuelta a la cuenta que se debitó).
        self._debited: set[UUID] = set()

    async def debit(self, account_id: UUID, amount: Money, reference_id: UUID) -> None:
        self.calls.append(LedgerCall("debit", account_id, amount, reference_id))
        if self._fail_debit:
            raise LedgerOperationError(f"Debit failed for account {account_id}")
        self._debited.add(account_id)

    async def credit(self, account_id: UUID, amount: Money, reference_id: UUID) -> None:
        self.calls.append(LedgerCall("credit", account_id, amount, reference_id))
        is_compensation = account_id in self._debited
        if is_compensation and self._fail_compensation:
            raise LedgerOperationError(f"Compensation failed for account {account_id}")
        if not is_compensation and self._fail_credit:
            raise LedgerOperationError(f"Credit failed for account {account_id}")
