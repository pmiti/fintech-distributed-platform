"""Tests unitarios de CreatePaymentUseCase, GetPaymentUseCase y los fakes.

RESPONSABILIDAD (tests unitarios de aplicación)
Cubren: camino feliz, reintento idempotente (sin tocar el ledger), conflicto de
idempotencia, fallo en débito, fallo en crédito con compensación exitosa, fallo en
compensación, lock de request en curso (rechazo con 0 llamadas al ledger y liberación
siempre), reference_id determinístico por paso, entradas inválidas (no se guarda ni se llama al ledger), consulta de un
pago y que el repositorio en memoria no comparte referencias.

POO / SOLID
- L y D: los casos de uso reales funcionan con InMemoryPaymentRepository y
  FakeLedgerGateway inyectados en lugar de los adaptadores reales.
- Las fixtures se anotan con los protocolos del dominio, no con las clases: mypy
  comprueba que los fakes cumplen el contrato.

NOTAS
"Son tests de comportamiento contra el caso de uso real con fakes, sin mocks frágiles.
Verifico el resultado (estado del pago) y la secuencia de llamadas al ledger, que es
lo que importa en una saga: que el dinero que sale, vuelva. No prueban concurrencia
ni caídas del proceso; eso llegará con PostgreSQL".

CÓMO CORRERLOS (desde services/payments-service)
    make test-unit
"""

from decimal import Decimal
from uuid import UUID, uuid4, uuid5

import pytest

from src.application.use_cases import (
    CreatePaymentResult,
    CreatePaymentUseCase,
    GetPaymentUseCase,
)
from src.domain.entities import Payment, PaymentStatus
from src.domain.exceptions import (
    IdempotencyConflictError,
    InvalidIdempotencyKeyError,
    PaymentNotFoundError,
    RequestInProgressError,
    SameAccountTransferError,
)
from src.domain.repositories import IdempotencyLock, LedgerGateway, PaymentRepository
from src.domain.value_objects import Money
from src.infrastructure.in_memory_repository import (
    FakeLedgerGateway,
    InMemoryIdempotencyLock,
    InMemoryPaymentEventPublisher,
    InMemoryPaymentRepository,
    LedgerCall,
)

SOURCE = uuid4()
DESTINATION = uuid4()
AMOUNT = Money(Decimal("100.00"), "USD")


# Cada test recibe un repositorio nuevo: no hay estado compartido entre tests.
@pytest.fixture
def repo() -> PaymentRepository:
    return InMemoryPaymentRepository()


def build(
    repo: PaymentRepository, ledger: LedgerGateway, lock: IdempotencyLock | None = None
) -> CreatePaymentUseCase:
    return CreatePaymentUseCase(
        repo, ledger, lock or InMemoryIdempotencyLock(), InMemoryPaymentEventPublisher()
    )


async def pay_result(
    use_case: CreatePaymentUseCase,
    key: str = "key-1",
    source: UUID = SOURCE,
    destination: UUID = DESTINATION,
    amount: Money = AMOUNT,
) -> CreatePaymentResult:
    return await use_case.execute(key, source, destination, amount)


async def pay(
    use_case: CreatePaymentUseCase,
    key: str = "key-1",
    source: UUID = SOURCE,
    destination: UUID = DESTINATION,
    amount: Money = AMOUNT,
) -> Payment:
    return (await pay_result(use_case, key, source, destination, amount)).payment


# step: "debit", "credit" o "compensate". Se recalcula con uuid5 a propósito: el test
# fija el contrato (qué reference_id recibe el ledger en cada paso), no repite el código.
def call(operation: str, account: UUID, payment: Payment, step: str) -> LedgerCall:
    return LedgerCall(operation, account, payment.amount, uuid5(payment.id, step))


# --- Camino feliz --------------------------------------------------------------
async def test_happy_path_completes_and_moves_money_once(repo: PaymentRepository) -> None:
    ledger = FakeLedgerGateway()
    payment = await pay(build(repo, ledger))

    assert payment.status is PaymentStatus.COMPLETED
    assert payment.failure_reason is None
    assert ledger.calls == [
        call("debit", SOURCE, payment, "debit"),
        call("credit", DESTINATION, payment, "credit"),
    ]


async def test_completed_payment_is_persisted(repo: PaymentRepository) -> None:
    payment = await pay(build(repo, FakeLedgerGateway()))
    stored = await repo.get_by_id(payment.id)
    assert stored is not None
    assert stored.status is PaymentStatus.COMPLETED


async def test_each_saga_step_uses_a_distinct_deterministic_reference_id(
    repo: PaymentRepository,
) -> None:
    ledger = FakeLedgerGateway(fail_credit=True)
    payment = await pay(build(repo, ledger))

    references = [ledger_call.reference_id for ledger_call in ledger.calls]
    assert len(set(references)) == 3  # débito, crédito y compensación no colisionan
    assert payment.id not in references  # ninguno reutiliza el id del pago
    assert references == [
        uuid5(payment.id, "debit"),
        uuid5(payment.id, "credit"),
        uuid5(payment.id, "compensate"),
    ]


# --- Idempotencia --------------------------------------------------------------
async def test_result_tells_created_payment_from_idempotent_replay(
    repo: PaymentRepository,
) -> None:
    use_case = build(repo, FakeLedgerGateway())
    first = await pay_result(use_case)
    second = await pay_result(use_case)

    assert first.created is True
    assert second.created is False
    assert second.payment.id == first.payment.id


async def test_retry_with_same_data_returns_same_payment_without_ledger_calls(
    repo: PaymentRepository,
) -> None:
    ledger = FakeLedgerGateway()
    use_case = build(repo, ledger)
    first = await pay(use_case)
    calls_after_first = list(ledger.calls)

    second = await pay(use_case)

    assert second.id == first.id
    assert second.status is PaymentStatus.COMPLETED
    assert ledger.calls == calls_after_first  # el ledger no se volvió a llamar


async def test_retry_of_failed_payment_returns_failed_without_ledger_calls(
    repo: PaymentRepository,
) -> None:
    ledger = FakeLedgerGateway(fail_debit=True)
    use_case = build(repo, ledger)
    first = await pay(use_case)

    second = await pay(use_case)

    assert second.id == first.id
    assert second.status is PaymentStatus.FAILED
    assert len(ledger.calls) == 1  # solo el débito original


@pytest.mark.parametrize(
    ("source", "destination", "amount"),
    [
        (uuid4(), DESTINATION, AMOUNT),
        (SOURCE, uuid4(), AMOUNT),
        (SOURCE, DESTINATION, Money(Decimal("100.01"), "USD")),
        (SOURCE, DESTINATION, Money(Decimal("100.00"), "EUR")),
    ],
    ids=["other_source", "other_destination", "other_amount", "other_currency"],
)
async def test_same_key_with_different_parameters_conflicts(
    repo: PaymentRepository, source: UUID, destination: UUID, amount: Money
) -> None:
    ledger = FakeLedgerGateway()
    use_case = build(repo, ledger)
    first = await pay(use_case)
    calls_after_first = list(ledger.calls)

    with pytest.raises(IdempotencyConflictError):
        await pay(use_case, source=source, destination=destination, amount=amount)

    assert ledger.calls == calls_after_first
    stored = await repo.get_by_idempotency_key("key-1")
    assert stored is not None
    assert stored.id == first.id


async def test_different_keys_create_different_payments(repo: PaymentRepository) -> None:
    use_case = build(repo, FakeLedgerGateway())
    first = await pay(use_case, key="key-1")
    second = await pay(use_case, key="key-2")
    assert first.id != second.id


# --- Fallo en débito -----------------------------------------------------------
async def test_debit_failure_marks_failed_and_never_credits(
    repo: PaymentRepository,
) -> None:
    ledger = FakeLedgerGateway(fail_debit=True)
    payment = await pay(build(repo, ledger))

    assert payment.status is PaymentStatus.FAILED
    assert payment.failure_reason is not None
    assert "Debit failed" in payment.failure_reason
    assert ledger.calls == [call("debit", SOURCE, payment, "debit")]  # nada que compensar
    stored = await repo.get_by_id(payment.id)
    assert stored is not None
    assert stored.status is PaymentStatus.FAILED


# --- Fallo en crédito y compensación ------------------------------------------
async def test_credit_failure_is_compensated_by_refunding_the_source(
    repo: PaymentRepository,
) -> None:
    ledger = FakeLedgerGateway(fail_credit=True)
    payment = await pay(build(repo, ledger))

    assert payment.status is PaymentStatus.COMPENSATED
    assert payment.failure_reason is not None
    assert "Credit failed" in payment.failure_reason
    assert ledger.calls == [
        call("debit", SOURCE, payment, "debit"),
        call("credit", DESTINATION, payment, "credit"),  # el que falló
        call("credit", SOURCE, payment, "compensate"),  # la compensación
    ]
    stored = await repo.get_by_id(payment.id)
    assert stored is not None
    assert stored.status is PaymentStatus.COMPENSATED


async def test_compensation_failure_is_recorded_for_manual_review(
    repo: PaymentRepository,
) -> None:
    ledger = FakeLedgerGateway(fail_credit=True, fail_compensation=True)
    payment = await pay(build(repo, ledger))

    assert payment.status is PaymentStatus.COMPENSATION_FAILED
    assert payment.failure_reason is not None
    assert "Credit failed" in payment.failure_reason
    assert "compensation failed" in payment.failure_reason
    assert len(ledger.calls) == 3  # se intentó compensar una sola vez
    stored = await repo.get_by_id(payment.id)
    assert stored is not None
    assert stored.status is PaymentStatus.COMPENSATION_FAILED


# --- Lock de request en curso -----------------------------------------------------
async def test_request_in_progress_is_rejected_without_touching_repo_or_ledger(
    repo: PaymentRepository,
) -> None:
    lock = InMemoryIdempotencyLock()
    lock.take("key-1")  # otro request con la misma clave todavía procesa
    ledger = FakeLedgerGateway()

    with pytest.raises(RequestInProgressError):
        await pay(build(repo, ledger, lock))

    assert ledger.calls == []
    assert await repo.get_by_idempotency_key("key-1") is None
    assert lock.held == {"key-1": "other-request"}  # no pisó ni liberó el lock ajeno


async def test_lock_is_released_after_success(repo: PaymentRepository) -> None:
    lock = InMemoryIdempotencyLock()
    use_case = build(repo, FakeLedgerGateway(), lock)

    await pay(use_case)

    assert lock.held == {}
    await pay(use_case)  # el reintento ya no choca con el lock


async def test_lock_is_released_after_a_ledger_failure(repo: PaymentRepository) -> None:
    lock = InMemoryIdempotencyLock()
    await pay(build(repo, FakeLedgerGateway(fail_debit=True), lock))
    assert lock.held == {}


class CrashingLedger:
    async def debit(self, account_id: UUID, amount: Money, reference_id: UUID) -> None:
        raise RuntimeError("boom")

    async def credit(self, account_id: UUID, amount: Money, reference_id: UUID) -> None:
        raise RuntimeError("boom")


async def test_lock_is_released_even_when_the_saga_crashes(repo: PaymentRepository) -> None:
    lock = InMemoryIdempotencyLock()
    with pytest.raises(RuntimeError):
        await pay(build(repo, CrashingLedger(), lock))
    assert lock.held == {}


async def test_invalid_input_does_not_take_the_lock(repo: PaymentRepository) -> None:
    lock = InMemoryIdempotencyLock()
    with pytest.raises(SameAccountTransferError):
        await pay(build(repo, FakeLedgerGateway(), lock), source=SOURCE, destination=SOURCE)
    assert lock.held == {}


# --- Entradas inválidas ------------------------------------------------------
async def test_same_account_is_rejected_before_any_side_effect(
    repo: PaymentRepository,
) -> None:
    ledger = FakeLedgerGateway()
    with pytest.raises(SameAccountTransferError):
        await pay(build(repo, ledger), source=SOURCE, destination=SOURCE)
    assert ledger.calls == []
    assert await repo.get_by_idempotency_key("key-1") is None


async def test_blank_idempotency_key_is_rejected(repo: PaymentRepository) -> None:
    ledger = FakeLedgerGateway()
    with pytest.raises(InvalidIdempotencyKeyError):
        await pay(build(repo, ledger), key="  ")
    assert ledger.calls == []


# La entrada inválida se rechaza incluso si la clave ya existe (se valida primero).
async def test_invalid_input_is_rejected_even_if_key_exists(
    repo: PaymentRepository,
) -> None:
    use_case = build(repo, FakeLedgerGateway())
    await pay(use_case)
    with pytest.raises(SameAccountTransferError):
        await pay(use_case, source=SOURCE, destination=SOURCE)


# --- GetPaymentUseCase ---------------------------------------------------------
async def test_get_payment_returns_existing_payment(repo: PaymentRepository) -> None:
    created = await pay(build(repo, FakeLedgerGateway()))
    found = await GetPaymentUseCase(repo).execute(created.id)
    assert found.id == created.id
    assert found.status is PaymentStatus.COMPLETED


async def test_get_unknown_payment_raises(repo: PaymentRepository) -> None:
    with pytest.raises(PaymentNotFoundError):
        await GetPaymentUseCase(repo).execute(uuid4())


# --- Repositorio en memoria ----------------------------------------------------
# Un cambio sobre la entidad devuelta no se persiste sin save(), como en una base real.
async def test_changes_without_save_are_not_persisted(repo: PaymentRepository) -> None:
    original = Payment(uuid4(), "key-copy", SOURCE, DESTINATION, AMOUNT)
    await repo.save(original)

    original.mark_completed()  # cambia el objeto local, pero no se guarda
    loaded = await repo.get_by_id(original.id)
    assert loaded is not None
    assert loaded is not original
    assert loaded.status is PaymentStatus.PENDING

    loaded.mark_failed("changed locally")  # tampoco se guarda
    reloaded = await repo.get_by_id(original.id)
    assert reloaded is not None
    assert reloaded.status is PaymentStatus.PENDING


async def test_repository_finds_payment_by_idempotency_key(
    repo: PaymentRepository,
) -> None:
    payment = Payment(uuid4(), "key-find", SOURCE, DESTINATION, AMOUNT)
    await repo.save(payment)
    found = await repo.get_by_idempotency_key("key-find")
    assert found is not None
    assert found.id == payment.id
    assert await repo.get_by_idempotency_key("other") is None
