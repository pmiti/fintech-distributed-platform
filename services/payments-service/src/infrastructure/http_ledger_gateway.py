"""Cliente HTTP del ledger-service: implementa LedgerGateway con httpx.

RESPONSABILIDAD (capa: infrastructure)
Traducir debit/credit del dominio a llamadas REST contra el ledger-service y las
respuestas o fallos de red a LedgerOperationError.

POO / SOLID
- Protocol sin herencia: no hereda de LedgerGateway; sus firmas coinciden y basta
  (los tests la anotan con el protocolo y mypy lo verifica).
- L: CreatePaymentUseCase puede usar esta clase o FakeLedgerGateway sin cambios.
- D: recibe el httpx.AsyncClient ya configurado (base_url, timeout) por el
  constructor; no crea conexiones ni lee Settings. Los tests inyectan un cliente con
  httpx.MockTransport, sin red.
- S: solo transporte y traducción de errores; la saga vive en el caso de uso.

EN LA ENTREVISTA
- "Todo lo que no sea un 2xx es un LedgerOperationError, y el mensaje que sube es
  seguro: solo dice qué pasó (código y categoría), nunca el cuerpo de la respuesta ni
  la excepción de httpx, que pueden traer URLs o detalles internos. El detalle
  completo va al log, correlacionado por X-Correlation-ID".
- Se reenvía X-Correlation-ID para seguir un pago por los logs de ambos servicios.
- Idempotencia: reference_id viaja en el body y el ledger lo deduplica (UNIQUE); un
  reintento del mismo paso no repite el movimiento.
- El mensaje de error termina en payment.failure_reason, que la API publica: por eso
  debe ser seguro y estable.
Límites: no hay reintentos ni circuit breaker (un timeout cuenta como fallo del paso;
si el ledger sí aplicó el movimiento antes de cortar, el estado real es incierto y
solo un reintento con el mismo reference_id lo aclararía). Un timeout en el débito
marca FAILED y un timeout en el crédito dispara la compensación.
"""

import logging
from uuid import UUID

import httpx

from src.domain.exceptions import LedgerOperationError
from src.domain.value_objects import Money
from src.infrastructure.logging import correlation_id_var

CORRELATION_ID_HEADER = "X-Correlation-ID"

logger = logging.getLogger(__name__)

# Causa visible por código HTTP. Cualquier otro código cae en una frase genérica.
_REASON_BY_STATUS: dict[int, str] = {
    404: "account not found",
    409: "operation rejected",
    422: "request not accepted",
}


class HttpLedgerGateway:
    """Cumple LedgerGateway sin heredar de él."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def debit(self, account_id: UUID, amount: Money, reference_id: UUID) -> None:
        await self._post("debit", account_id, amount, reference_id)

    async def credit(self, account_id: UUID, amount: Money, reference_id: UUID) -> None:
        await self._post("credit", account_id, amount, reference_id)

    async def _post(
        self, operation: str, account_id: UUID, amount: Money, reference_id: UUID
    ) -> None:
        # El dinero viaja como string: un número JSON podría perder precisión (float).
        payload = {
            "amount": str(amount.amount),
            "currency": amount.currency,
            "reference_id": str(reference_id),
        }
        # El ID sale del ContextVar que llenó el middleware: la capa de aplicación no
        # necesita pasarlo. Sin request en curso (p. ej. un script) no hay header.
        headers: dict[str, str] = {}
        correlation_id = correlation_id_var.get()
        if correlation_id is not None:
            headers[CORRELATION_ID_HEADER] = correlation_id

        try:
            response = await self._client.post(
                f"/accounts/{account_id}/{operation}", json=payload, headers=headers
            )
        except httpx.TimeoutException as error:
            logger.warning(
                "Ledger %s timed out", operation, extra={"error": type(error).__name__}
            )
            raise LedgerOperationError(f"Ledger {operation} timed out") from error
        except httpx.HTTPError as error:
            # Red caída, DNS, conexión rechazada, respuesta cortada, etc.
            logger.warning(
                "Ledger %s unreachable", operation, extra={"error": type(error).__name__}
            )
            raise LedgerOperationError(f"Ledger {operation} unreachable") from error

        if response.is_success:
            return
        logger.warning(
            "Ledger %s rejected",
            operation,
            extra={"status_code": response.status_code},
        )
        raise LedgerOperationError(self._failure_message(operation, response.status_code))

    # Solo código y categoría: nunca response.text ni response.json().
    @staticmethod
    def _failure_message(operation: str, status_code: int) -> str:
        if status_code >= 500:
            reason = "ledger unavailable"
        else:
            reason = _REASON_BY_STATUS.get(status_code, "unexpected response")
        return f"Ledger {operation} failed: {reason} (HTTP {status_code})"
