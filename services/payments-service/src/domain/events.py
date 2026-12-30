"""Eventos de dominio: el resultado final de un pago.

RESPONSABILIDAD (capa: domain)
Describir QUÉ pasó con un pago (completado, fallido, compensado o compensación
fallida). No sabe de JSON, colas ni correlation_id: eso es de infrastructure.

POO / SOLID
- Value Object: PaymentEvent es @dataclass(frozen=True): un hecho ya ocurrido no cambia.
- Factory: PaymentEvent.from_payment() es el único lugar que traduce estado a tipo de
  evento.
- S: solo representa el hecho; serializarlo y publicarlo son de otros.

NOTAS
"El event_id es uuid5(payment.id, event_type): determinístico, como los reference_id de
la saga. Si dos procesos publican el mismo resultado del mismo pago, el consumidor lo
descarta por duplicado".
Límite: el evento lleva el estado del pago, no un historial de pasos.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid5

from src.domain.entities import Payment, PaymentStatus
from src.domain.exceptions import InvalidPaymentStateError
from src.domain.value_objects import Money


class PaymentEventType(StrEnum):
    COMPLETED = "PaymentCompleted"
    FAILED = "PaymentFailed"
    COMPENSATED = "PaymentCompensated"
    COMPENSATION_FAILED = "PaymentCompensationFailed"


# PENDING no está: solo los estados finales generan evento.
_TYPE_BY_STATUS = {
    PaymentStatus.COMPLETED: PaymentEventType.COMPLETED,
    PaymentStatus.FAILED: PaymentEventType.FAILED,
    PaymentStatus.COMPENSATED: PaymentEventType.COMPENSATED,
    PaymentStatus.COMPENSATION_FAILED: PaymentEventType.COMPENSATION_FAILED,
}


@dataclass(frozen=True)
class PaymentEvent:
    event_id: UUID
    event_type: PaymentEventType
    occurred_at: datetime  # UTC: el momento en que el pago llegó a su estado final
    payment_id: UUID
    source_account_id: UUID
    destination_account_id: UUID
    amount: Money
    status: PaymentStatus
    failure_reason: str | None

    # Copia los datos: el evento no cambia aunque después cambie la entidad.
    @classmethod
    def from_payment(cls, payment: Payment) -> PaymentEvent:
        event_type = _TYPE_BY_STATUS.get(payment.status)
        if event_type is None:
            raise InvalidPaymentStateError(f"Payment {payment.id} has no final status yet")
        return cls(
            event_id=uuid5(payment.id, event_type),
            event_type=event_type,
            occurred_at=payment.updated_at,
            payment_id=payment.id,
            source_account_id=payment.source_account_id,
            destination_account_id=payment.destination_account_id,
            amount=payment.amount,
            status=payment.status,
            failure_reason=payment.failure_reason,
        )
