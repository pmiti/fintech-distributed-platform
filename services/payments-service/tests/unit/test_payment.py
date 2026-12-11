"""Tests unitarios de la entidad Payment.

RESPONSABILIDAD (tests unitarios de dominio)
Cubren: estado inicial, misma cuenta de origen y destino, clave de idempotencia
vacía, las cuatro transiciones desde PENDING, transiciones inválidas desde estados
terminales (el pago queda intacto) y restore().

POO / SOLID
No aplica: son pruebas de una entidad sin dependencias.

EN LA ENTREVISTA
"Pruebo la máquina de estados completa con parametrize: desde cada estado terminal,
cada transición posible debe fallar y no modificar el pago".

CÓMO CORRERLOS (desde services/payments-service)
    make test-unit
"""

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from src.domain.entities import Payment, PaymentStatus
from src.domain.exceptions import (
    InvalidIdempotencyKeyError,
    InvalidPaymentStateError,
    SameAccountTransferError,
)
from src.domain.value_objects import Money

SOURCE = uuid4()
DESTINATION = uuid4()
AMOUNT = Money(Decimal("25.00"), "USD")


def make_payment(
    key: str = "key-1", source: UUID = SOURCE, destination: UUID = DESTINATION
) -> Payment:
    return Payment(uuid4(), key, source, destination, AMOUNT)


# --- Construcción ------------------------------------------------------------
def test_new_payment_is_pending_without_failure_reason() -> None:
    payment = make_payment()
    assert payment.status is PaymentStatus.PENDING
    assert payment.failure_reason is None
    assert payment.idempotency_key == "key-1"
    assert payment.source_account_id == SOURCE
    assert payment.destination_account_id == DESTINATION
    assert payment.amount == AMOUNT


def test_new_payment_has_utc_timestamps() -> None:
    payment = make_payment()
    assert payment.created_at.tzinfo is UTC
    assert payment.created_at == payment.updated_at


def test_same_source_and_destination_is_rejected() -> None:
    with pytest.raises(SameAccountTransferError):
        make_payment(source=SOURCE, destination=SOURCE)


@pytest.mark.parametrize("key", ["", "   ", "\t"])
def test_blank_idempotency_key_is_rejected(key: str) -> None:
    with pytest.raises(InvalidIdempotencyKeyError):
        make_payment(key=key)


# --- Transiciones válidas ----------------------------------------------------
def test_mark_completed() -> None:
    payment = make_payment()
    payment.mark_completed()
    assert payment.status is PaymentStatus.COMPLETED
    assert payment.failure_reason is None
    assert payment.updated_at >= payment.created_at


@pytest.mark.parametrize(
    ("transition", "expected"),
    [
        (Payment.mark_failed, PaymentStatus.FAILED),
        (Payment.mark_compensated, PaymentStatus.COMPENSATED),
        (Payment.mark_compensation_failed, PaymentStatus.COMPENSATION_FAILED),
    ],
)
def test_transitions_with_reason_store_the_reason(
    transition: Callable[[Payment, str], None], expected: PaymentStatus
) -> None:
    payment = make_payment()
    transition(payment, "ledger said no")
    assert payment.status is expected
    assert payment.failure_reason == "ledger said no"


# --- Transiciones inválidas --------------------------------------------------
# Desde cualquier estado terminal ninguna transición es legal, y el pago queda igual.
@pytest.mark.parametrize(
    "to_terminal",
    [
        lambda p: p.mark_completed(),
        lambda p: p.mark_failed("first"),
        lambda p: p.mark_compensated("first"),
        lambda p: p.mark_compensation_failed("first"),
    ],
    ids=["completed", "failed", "compensated", "compensation_failed"],
)
@pytest.mark.parametrize(
    "next_transition",
    [
        lambda p: p.mark_completed(),
        lambda p: p.mark_failed("second"),
        lambda p: p.mark_compensated("second"),
        lambda p: p.mark_compensation_failed("second"),
    ],
    ids=["to_completed", "to_failed", "to_compensated", "to_compensation_failed"],
)
def test_terminal_states_reject_any_transition(
    to_terminal: Callable[[Payment], None], next_transition: Callable[[Payment], None]
) -> None:
    payment = make_payment()
    to_terminal(payment)
    status, reason, updated_at = payment.status, payment.failure_reason, payment.updated_at
    with pytest.raises(InvalidPaymentStateError):
        next_transition(payment)
    assert (payment.status, payment.failure_reason, payment.updated_at) == (
        status,
        reason,
        updated_at,
    )


# --- restore() ---------------------------------------------------------------
def test_restore_rebuilds_state_without_transitions() -> None:
    payment_id = uuid4()
    created = datetime(2026, 1, 1, tzinfo=UTC)
    updated = datetime(2026, 1, 2, tzinfo=UTC)
    payment = Payment.restore(
        payment_id=payment_id,
        idempotency_key="key-r",
        source_account_id=SOURCE,
        destination_account_id=DESTINATION,
        amount=AMOUNT,
        status=PaymentStatus.COMPENSATED,
        failure_reason="credit failed",
        created_at=created,
        updated_at=updated,
    )
    assert payment.id == payment_id
    assert payment.status is PaymentStatus.COMPENSATED
    assert payment.failure_reason == "credit failed"
    assert (payment.created_at, payment.updated_at) == (created, updated)


def test_restore_still_enforces_invariants() -> None:
    with pytest.raises(SameAccountTransferError):
        Payment.restore(
            payment_id=uuid4(),
            idempotency_key="key-r",
            source_account_id=SOURCE,
            destination_account_id=SOURCE,
            amount=AMOUNT,
            status=PaymentStatus.PENDING,
            failure_reason=None,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
