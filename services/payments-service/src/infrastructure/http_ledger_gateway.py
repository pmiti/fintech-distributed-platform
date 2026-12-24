"""Cliente HTTP del ledger-service: implementa LedgerGateway con httpx.

RESPONSABILIDAD (capa: infrastructure)
Traducir debit/credit del dominio a llamadas REST contra el ledger-service y las
respuestas o fallos de red a LedgerOperationError, reintentando los fallos transitorios.

POO / SOLID
- Protocol sin herencia: no hereda de LedgerGateway; sus firmas coinciden y basta
  (los tests la anotan con el protocolo y mypy lo verifica).
- L: CreatePaymentUseCase puede usar esta clase o FakeLedgerGateway sin cambios.
- D: recibe el httpx.AsyncClient ya configurado (base_url, timeout) por el
  constructor; no crea conexiones ni lee Settings. Los tests inyectan un cliente con
  httpx.MockTransport, sin red.
- S: solo transporte, reintentos y traducción de errores; la saga vive en el caso de
  uso. La política (cuántos intentos, cuánto esperar) es un Value Object aparte
  (RetryPolicy, frozen) y la espera es inyectable (sleep): los tests no duermen.
- O: cambiar la política no toca el código del gateway, solo el objeto que recibe.

NOTAS
- "Todo lo que no sea un 2xx es un LedgerOperationError, y el mensaje que sube es
  seguro: solo dice qué pasó (código y categoría), nunca el cuerpo de la respuesta ni
  la excepción de httpx, que pueden traer URLs o detalles internos. El detalle
  completo va al log, correlacionado por X-Correlation-ID".
- Se reenvía X-Correlation-ID para seguir un pago por los logs de ambos servicios.
- Idempotencia: reference_id viaja en el body y el ledger lo deduplica (UNIQUE); un
  reintento del mismo paso no repite el movimiento.
- El mensaje de error termina en payment.failure_reason, que la API publica: por eso
  debe ser seguro y estable.
- Reintentos: se reintenta un fallo transitorio (timeout, error de red, 5xx) hasta
  max_attempts intentos EN TOTAL, esperando entre intentos un backoff exponencial con
  jitter completo: random(0, min(max_delay, base_delay * 2^(intento-1))). El jitter
  evita que muchos clientes reintenten a la vez ("thundering herd"). Un 4xx (404, 409,
  422...) es una respuesta definitiva: no se reintenta. Es seguro reintentar porque
  cada intento envía el mismo reference_id y el ledger no repite el movimiento.
Límites: no hay circuit breaker. Si se agotan los intentos, el paso sigue contando como
fallo: un timeout en el débito marca FAILED y uno en el crédito dispara la
compensación, aunque el ledger haya aplicado el movimiento sin llegar a responder (el
estado real es incierto; reintentar reduce esa ventana pero no la elimina). La
espera máxima de un paso es ~ max_attempts * timeout + las esperas; con los valores
por defecto (3 x 5 s) un request puede tardar más de 15 s si el ledger no responde.
"""

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from uuid import UUID

import httpx

from src.domain.exceptions import LedgerOperationError
from src.domain.value_objects import Money
from src.infrastructure.config import Settings
from src.infrastructure.logging import correlation_id_var

CORRELATION_ID_HEADER = "X-Correlation-ID"

logger = logging.getLogger(__name__)

# Causa visible por código HTTP. Cualquier otro código cae en una frase genérica.
_REASON_BY_STATUS: dict[int, str] = {
    404: "account not found",
    409: "operation rejected",
    422: "request not accepted",
}


# frozen=True: la política es un valor, no cambia mientras el gateway la usa.
@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3  # intentos en total, el primero incluido (1 = sin reintentos)
    base_delay_seconds: float = 0.2
    max_delay_seconds: float = 2.0

    def __post_init__(self) -> None:
        if self.max_attempts < 1 or self.base_delay_seconds < 0 or self.max_delay_seconds < 0:
            raise ValueError("Invalid retry policy")

    @classmethod
    def from_settings(cls, settings: Settings) -> "RetryPolicy":
        return cls(
            settings.ledger_retry_max_attempts,
            settings.ledger_retry_base_delay_seconds,
            settings.ledger_retry_max_delay_seconds,
        )

    # Jitter completo: un valor al azar entre 0 y el tope exponencial. `attempt` es el
    # intento que acaba de fallar (1 = el primero).
    def delay_after(self, attempt: int) -> float:
        cap = min(self.max_delay_seconds, self.base_delay_seconds * 2 ** (attempt - 1))
        return random.uniform(0, cap)


# Marca interna de "vale la pena reintentar". Hereda de LedgerOperationError: si se
# agotan los intentos sube tal cual y la saga la trata como cualquier fallo del ledger.
class _TransientLedgerError(LedgerOperationError):
    pass


class HttpLedgerGateway:
    """Cumple LedgerGateway sin heredar de él."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        retry_policy: RetryPolicy | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client = client
        self._retry_policy = retry_policy or RetryPolicy()
        self._sleep = sleep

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

        policy = self._retry_policy
        for attempt in range(1, policy.max_attempts + 1):
            try:
                await self._send_once(operation, account_id, payload, headers)
                return
            except _TransientLedgerError:
                if attempt == policy.max_attempts:
                    raise
                delay = policy.delay_after(attempt)
                logger.warning(
                    "Ledger %s failed transiently, retrying",
                    operation,
                    extra={"attempt": attempt, "delay_seconds": round(delay, 3)},
                )
                await self._sleep(delay)

    async def _send_once(
        self, operation: str, account_id: UUID, payload: dict[str, str], headers: dict[str, str]
    ) -> None:
        try:
            response = await self._client.post(
                f"/accounts/{account_id}/{operation}", json=payload, headers=headers
            )
        except httpx.TimeoutException as error:
            logger.warning("Ledger %s timed out", operation, extra={"error": type(error).__name__})
            raise _TransientLedgerError(f"Ledger {operation} timed out") from error
        except httpx.HTTPError as error:
            # Red caída, DNS, conexión rechazada, respuesta cortada, etc.
            logger.warning(
                "Ledger %s unreachable", operation, extra={"error": type(error).__name__}
            )
            raise _TransientLedgerError(f"Ledger {operation} unreachable") from error

        if response.is_success:
            return
        logger.warning(
            "Ledger %s rejected",
            operation,
            extra={"status_code": response.status_code},
        )
        message = self._failure_message(operation, response.status_code)
        # 5xx: el ledger falló, no rechazó el pedido; puede andar en el próximo intento.
        if response.status_code >= 500:
            raise _TransientLedgerError(message)
        raise LedgerOperationError(message)

    # Solo código y categoría: nunca response.text ni response.json().
    @staticmethod
    def _failure_message(operation: str, status_code: int) -> str:
        if status_code >= 500:
            reason = "ledger unavailable"
        else:
            reason = _REASON_BY_STATUS.get(status_code, "unexpected response")
        return f"Ledger {operation} failed: {reason} (HTTP {status_code})"
