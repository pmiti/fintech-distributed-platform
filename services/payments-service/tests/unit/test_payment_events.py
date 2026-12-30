"""Tests unitarios de los eventos de pago y de su contrato JSON.

RESPONSABILIDAD (tests unitarios de dominio y aplicación)
Cubren: qué evento sale por cada estado final, que el sobre cumpla
contracts/payment-events/v1.json, que se publique después de guardar, también al
recuperar, que un reintento no publique de nuevo y que un fallo al publicar no rompa el
pago.

POO / SOLID
- L y D: la saga real corre con fakes inyectados.
- Herencia solo en el fake: StatusRecordingPublisher observa qué había guardado en el
  repositorio al momento de publicar.

NOTAS
"El test valida el JSON contra el mismo archivo que usará el consumidor: si el productor
se desvía del contrato, falla aquí".

CÓMO CORRERLOS (desde services/payments-service)
    make test-unit
"""

import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from jsonschema import Draft202012Validator, FormatChecker, ValidationError

from src.application.use_cases import (
    CreatePaymentUseCase,
    PaymentSaga,
    RecoverPendingPaymentsUseCase,
)
from src.domain.entities import Payment, PaymentStatus
from src.domain.events import PaymentEvent, PaymentEventType
from src.domain.exceptions import InvalidPaymentStateError
from src.domain.value_objects import Money
from src.infrastructure.event_publisher import to_envelope
from src.infrastructure.in_memory_repository import (
    FakeLedgerGateway,
    InMemoryIdempotencyLock,
    InMemoryPaymentEventPublisher,
    InMemoryPaymentRepository,
)
from src.infrastructure.logging import correlation_id_var

SCHEMA_PATH = Path(__file__).parents[4] / "contracts" / "payment-events" / "v1.json"
VALIDATOR = Draft202012Validator(
    json.loads(SCHEMA_PATH.read_text()), format_checker=FormatChecker()
)


def new_payment() -> Payment:
    return Payment(uuid4(), "key-1", uuid4(), uuid4(), Money(Decimal("100"), "USD"))


@pytest.mark.parametrize(
    ("ledger", "status", "event_type"),
    [
        (FakeLedgerGateway(), PaymentStatus.COMPLETED, PaymentEventType.COMPLETED),
        (FakeLedgerGateway(fail_debit=True), PaymentStatus.FAILED, PaymentEventType.FAILED),
        (
            FakeLedgerGateway(fail_credit=True),
            PaymentStatus.COMPENSATED,
            PaymentEventType.COMPENSATED,
        ),
        (
            FakeLedgerGateway(fail_credit=True, fail_compensation=True),
            PaymentStatus.COMPENSATION_FAILED,
            PaymentEventType.COMPENSATION_FAILED,
        ),
    ],
    ids=["completed", "failed", "compensated", "compensation_failed"],
)
async def test_each_final_status_publishes_one_valid_event(
    ledger: FakeLedgerGateway, status: PaymentStatus, event_type: PaymentEventType
) -> None:
    publisher = InMemoryPaymentEventPublisher()
    payment = new_payment()

    await PaymentSaga(InMemoryPaymentRepository(), ledger, publisher).run(payment)

    [event] = publisher.events
    assert (event.event_type, event.status) == (event_type, status)
    assert event.payment_id == payment.id
    assert event.occurred_at == payment.updated_at
    envelope = to_envelope(event)
    VALIDATOR.validate(envelope)
    assert envelope["payload"] == {
        "payment_id": str(payment.id),
        "source_account_id": str(payment.source_account_id),
        "destination_account_id": str(payment.destination_account_id),
        "amount": "100.00",
        "currency": "USD",
        "status": status.value,
        "failure_reason": payment.failure_reason,
    }


async def test_event_is_published_after_the_final_status_is_saved() -> None:
    repo = InMemoryPaymentRepository()

    class StatusRecordingPublisher(InMemoryPaymentEventPublisher):
        stored_status: PaymentStatus | None = None

        async def publish(self, event: PaymentEvent) -> None:
            stored = await repo.get_by_id(event.payment_id)
            assert stored is not None
            self.stored_status = stored.status

    publisher = StatusRecordingPublisher()
    await PaymentSaga(repo, FakeLedgerGateway(), publisher).run(new_payment())

    assert publisher.stored_status is PaymentStatus.COMPLETED


async def test_publish_failure_does_not_break_the_payment() -> None:
    repo = InMemoryPaymentRepository()
    saga = PaymentSaga(repo, FakeLedgerGateway(), InMemoryPaymentEventPublisher(fail=True))

    payment = await saga.run(new_payment())

    stored = await repo.get_by_id(payment.id)
    assert stored is not None
    assert stored.status is PaymentStatus.COMPLETED


async def test_recovery_publishes_the_event_of_the_resumed_payment() -> None:
    repo, publisher = InMemoryPaymentRepository(), InMemoryPaymentEventPublisher()
    payment = new_payment()
    await repo.save(payment)
    saga = PaymentSaga(repo, FakeLedgerGateway(), publisher)

    # Umbral negativo: el pago recién creado ya cuenta como huérfano.
    recovery = RecoverPendingPaymentsUseCase(repo, saga, InMemoryIdempotencyLock())
    await recovery.execute(timedelta(seconds=-1))

    [event] = publisher.events
    assert (event.payment_id, event.event_type) == (payment.id, PaymentEventType.COMPLETED)


async def test_idempotent_replay_does_not_publish_again() -> None:
    publisher = InMemoryPaymentEventPublisher()
    use_case = CreatePaymentUseCase(
        InMemoryPaymentRepository(), FakeLedgerGateway(), InMemoryIdempotencyLock(), publisher
    )
    source, destination, amount = uuid4(), uuid4(), Money(Decimal("5.00"), "USD")

    await use_case.execute("key-1", source, destination, amount)
    await use_case.execute("key-1", source, destination, amount)

    assert len(publisher.events) == 1


def test_event_id_is_deterministic_per_payment_and_type() -> None:
    payment = new_payment()
    payment.mark_completed()
    assert (
        PaymentEvent.from_payment(payment).event_id == PaymentEvent.from_payment(payment).event_id
    )


def test_pending_payment_has_no_event() -> None:
    with pytest.raises(InvalidPaymentStateError):
        PaymentEvent.from_payment(new_payment())


@pytest.mark.parametrize("correlation_id", ["trace-1", None])
def test_envelope_carries_the_correlation_id(correlation_id: str | None) -> None:
    payment = new_payment()
    payment.mark_completed()
    token = correlation_id_var.set(correlation_id)
    try:
        envelope = to_envelope(PaymentEvent.from_payment(payment))
    finally:
        correlation_id_var.reset(token)

    assert envelope["correlation_id"] == correlation_id
    VALIDATOR.validate(envelope)


# El schema también tiene que rechazar: un validador que acepta todo no prueba nada.
def test_schema_rejects_a_status_that_does_not_match_the_event_type() -> None:
    payment = new_payment()
    payment.mark_completed()
    envelope = to_envelope(PaymentEvent.from_payment(payment))
    envelope["event_type"] = "PaymentFailed"

    with pytest.raises(ValidationError):
        VALIDATOR.validate(envelope)
