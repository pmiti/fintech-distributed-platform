"""Tests unitarios de RecoverPendingPaymentsUseCase y de list_pending_older_than.

RESPONSABILIDAD (tests unitarios de aplicación)
Cubren: reanudar un PENDING viejo hasta COMPLETED, reutilizar los reference_id de la
saga original, ignorar pagos recientes o ya terminados, respetar el límite y el
orden, compensar si el crédito falla al reanudar, no frenar el lote ante una
excepción inesperada, saltear un pago con el lock tomado o ya resuelto desde la consulta
y liberar el lock siempre.

POO / SOLID
- L y D: el caso de uso real corre con InMemoryPaymentRepository y fakes del ledger
  inyectados; no se mockean métodos.
- ExplodingLedger es un fake mínimo local que cumple LedgerGateway por estructura.

NOTAS
"Simulo el proceso caído guardando un PENDING con fecha vieja (Payment.restore), que
es exactamente lo que queda en la base. Verifico que los reference_id sean los mismos
que usaría la saga original: eso es lo que hace segura la recuperación, porque el
ledger no repite un movimiento con el mismo id". Límite: el fake del ledger no
deduplica por reference_id; esa propiedad es del ledger real y se cubre allí.

CÓMO CORRERLOS (desde services/payments-service)
    make test-unit
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4, uuid5

from src.application.use_cases import PaymentSaga, RecoverPendingPaymentsUseCase
from src.domain.entities import Payment, PaymentStatus
from src.domain.value_objects import Money
from src.infrastructure.in_memory_repository import (
    FakeLedgerGateway,
    InMemoryIdempotencyLock,
    InMemoryPaymentEventPublisher,
    InMemoryPaymentRepository,
)

AMOUNT = Money(Decimal("50.00"), "USD")
THRESHOLD = timedelta(minutes=5)


def stored_payment(
    key: str, age: timedelta, status: PaymentStatus = PaymentStatus.PENDING
) -> Payment:
    created = datetime.now(UTC) - age
    return Payment.restore(
        payment_id=uuid4(),
        idempotency_key=key,
        source_account_id=uuid4(),
        destination_account_id=uuid4(),
        amount=AMOUNT,
        status=status,
        failure_reason=None,
        created_at=created,
        updated_at=created,
    )


def build(
    repo: InMemoryPaymentRepository, ledger: FakeLedgerGateway
) -> RecoverPendingPaymentsUseCase:
    return RecoverPendingPaymentsUseCase(
        repo, PaymentSaga(repo, ledger, InMemoryPaymentEventPublisher()), InMemoryIdempotencyLock()
    )


async def test_resumes_old_pending_payment_with_the_original_reference_ids() -> None:
    repo, ledger = InMemoryPaymentRepository(), FakeLedgerGateway()
    payment = stored_payment("old", timedelta(hours=1))
    await repo.save(payment)

    result = await build(repo, ledger).execute(THRESHOLD)

    assert (result.found, result.resumed, result.errors) == (1, 1, 0)
    stored = await repo.get_by_id(payment.id)
    assert stored is not None
    assert stored.status is PaymentStatus.COMPLETED
    assert [c.reference_id for c in ledger.calls] == [
        uuid5(payment.id, "debit"),
        uuid5(payment.id, "credit"),
    ]


async def test_ignores_recent_and_finished_payments() -> None:
    repo, ledger = InMemoryPaymentRepository(), FakeLedgerGateway()
    await repo.save(stored_payment("recent", timedelta(minutes=1)))
    await repo.save(stored_payment("done", timedelta(hours=1), PaymentStatus.COMPLETED))
    await repo.save(stored_payment("failed", timedelta(hours=1), PaymentStatus.FAILED))

    result = await build(repo, ledger).execute(THRESHOLD)

    assert result.found == 0
    assert ledger.calls == []


async def test_respects_limit_and_takes_the_oldest_first() -> None:
    repo, ledger = InMemoryPaymentRepository(), FakeLedgerGateway()
    newest = stored_payment("newest", timedelta(hours=1))
    oldest = stored_payment("oldest", timedelta(hours=3))
    middle = stored_payment("middle", timedelta(hours=2))
    for payment in (newest, oldest, middle):
        await repo.save(payment)

    result = await build(repo, ledger).execute(THRESHOLD, limit=2)

    assert result.found == 2
    statuses = {
        p.id: (await repo.get_by_id(p.id)).status  # type: ignore[union-attr]
        for p in (newest, oldest, middle)
    }
    assert statuses[oldest.id] is PaymentStatus.COMPLETED
    assert statuses[middle.id] is PaymentStatus.COMPLETED
    assert statuses[newest.id] is PaymentStatus.PENDING


async def test_credit_failure_while_resuming_is_compensated() -> None:
    repo, ledger = InMemoryPaymentRepository(), FakeLedgerGateway(fail_credit=True)
    payment = stored_payment("old", timedelta(hours=1))
    await repo.save(payment)

    await build(repo, ledger).execute(THRESHOLD)

    stored = await repo.get_by_id(payment.id)
    assert stored is not None
    assert stored.status is PaymentStatus.COMPENSATED


async def test_second_run_finds_nothing_left_to_recover() -> None:
    repo, ledger = InMemoryPaymentRepository(), FakeLedgerGateway()
    await repo.save(stored_payment("old", timedelta(hours=1)))
    use_case = build(repo, ledger)

    await use_case.execute(THRESHOLD)
    second = await use_case.execute(THRESHOLD)

    assert second.found == 0


class ExplodingLedger:
    """Falla con una excepción inesperada (no LedgerOperationError) en el débito."""

    async def debit(self, account_id: UUID, amount: Money, reference_id: UUID) -> None:
        raise RuntimeError("boom")

    async def credit(self, account_id: UUID, amount: Money, reference_id: UUID) -> None:
        raise RuntimeError("boom")


async def test_unexpected_error_is_counted_and_does_not_stop_the_batch() -> None:
    repo = InMemoryPaymentRepository()
    first = stored_payment("a", timedelta(hours=2))
    second = stored_payment("b", timedelta(hours=1))
    await repo.save(first)
    await repo.save(second)

    result = await RecoverPendingPaymentsUseCase(
        repo,
        PaymentSaga(repo, ExplodingLedger(), InMemoryPaymentEventPublisher()),
        InMemoryIdempotencyLock(),
    ).execute(THRESHOLD)

    assert (result.found, result.resumed, result.errors) == (2, 0, 2)
    for payment in (first, second):
        stored = await repo.get_by_id(payment.id)
        assert stored is not None
        assert stored.status is PaymentStatus.PENDING  # sigue pendiente para la próxima corrida


async def test_payment_locked_by_another_process_is_skipped() -> None:
    repo, ledger, lock = InMemoryPaymentRepository(), FakeLedgerGateway(), InMemoryIdempotencyLock()
    await repo.save(stored_payment("busy", timedelta(hours=1)))
    assert await lock.acquire("busy")  # otro proceso lo tiene

    result = await RecoverPendingPaymentsUseCase(
        repo, PaymentSaga(repo, ledger, InMemoryPaymentEventPublisher()), lock
    ).execute(THRESHOLD)

    assert (result.found, result.resumed, result.skipped, result.errors) == (1, 0, 1, 0)
    assert ledger.calls == []


class StaleRepository(InMemoryPaymentRepository):
    """La consulta del lote devuelve un PENDING que otro proceso ya terminó."""

    async def list_pending_older_than(self, cutoff: datetime, limit: int) -> list[Payment]:
        return [stored_payment("stale", timedelta(hours=1))]

    async def get_by_id(self, payment_id: UUID) -> Payment | None:
        return stored_payment("stale", timedelta(hours=1), PaymentStatus.COMPLETED)


async def test_payment_finished_after_the_query_is_skipped() -> None:
    repo, ledger = StaleRepository(), FakeLedgerGateway()

    result = await build(repo, ledger).execute(THRESHOLD)

    assert (result.resumed, result.skipped) == (0, 1)
    assert ledger.calls == []


async def test_lock_is_released_even_if_the_saga_explodes() -> None:
    repo, lock = InMemoryPaymentRepository(), InMemoryIdempotencyLock()
    await repo.save(stored_payment("boom", timedelta(hours=1)))

    await RecoverPendingPaymentsUseCase(
        repo, PaymentSaga(repo, ExplodingLedger(), InMemoryPaymentEventPublisher()), lock
    ).execute(THRESHOLD)

    assert await lock.acquire("boom") is not None
