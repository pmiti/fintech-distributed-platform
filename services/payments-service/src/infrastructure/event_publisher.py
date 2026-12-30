"""Sobre JSON de los eventos de pago y publicador que los escribe en el log.

RESPONSABILIDAD (capa: infrastructure)
Convertir un PaymentEvent en el JSON del contrato (contracts/payment-events/v1.json) y
ofrecer un PaymentEventPublisher mientras no hay cola.

POO / SOLID
- L y D: LoggingPaymentEventPublisher cumple PaymentEventPublisher por estructura; el
  de SQS lo reemplazará sin tocar la saga.
- S: to_envelope() solo serializa; el publicador solo envía (hoy, al log).

NOTAS
"El dominio no conoce el correlation_id: es un dato de trazabilidad que agrego al
serializar, desde el mismo ContextVar que usan los logs".
Límites: no envía nada fuera del proceso. correlation_id es null cuando no hay contexto
(comando recover_pending).
"""

import json
import logging

from src.domain.events import PaymentEvent
from src.infrastructure.logging import correlation_id_var

SCHEMA_VERSION = 1

logger = logging.getLogger(__name__)


def to_envelope(event: PaymentEvent) -> dict[str, object]:
    return {
        "event_id": str(event.event_id),
        "event_type": event.event_type.value,
        "schema_version": SCHEMA_VERSION,
        "occurred_at": event.occurred_at.isoformat(),
        "correlation_id": correlation_id_var.get(),
        "payload": {
            "payment_id": str(event.payment_id),
            "source_account_id": str(event.source_account_id),
            "destination_account_id": str(event.destination_account_id),
            # String con 2 decimales, igual que la API: en JSON un número se lee como float.
            "amount": f"{event.amount.amount:.2f}",
            "currency": event.amount.currency,
            "status": event.status.value,
            "failure_reason": event.failure_reason,
        },
    }


class LoggingPaymentEventPublisher:
    async def publish(self, event: PaymentEvent) -> None:
        logger.info("Payment event: %s", json.dumps(to_envelope(event)))
