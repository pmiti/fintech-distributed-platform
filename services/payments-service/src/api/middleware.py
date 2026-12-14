"""Propagación de X-Correlation-ID y log de cada request (middleware ASGI puro).

RESPONSABILIDAD (capa: api)
Asignar un ID a cada request, devolverlo en la respuesta (también en los 500) y
registrar método, ruta, estado y duración.

POO / SOLID
- Protocolo ASGI (duck typing): cualquier objeto con __call__(scope, receive,
  send) es una app ASGI; no hace falta heredar.
- Patrón Decorator: envuelve otra app y añade comportamiento sin modificarla (O).
- Composición: recibe la app interna por el constructor.
- S: solo trazabilidad y red de seguridad ante errores no manejados.

EN LA ENTREVISTA
- "El correlation ID permite seguir un request en los logs de todos los servicios.
  Este servicio lo reenvía al ledger-service desde HttpLedgerGateway
  (infrastructure), leyéndolo del mismo ContextVar".
- "Uso ASGI puro porque BaseHTTPMiddleware tiene limitaciones conocidas al
  propagar contextvars".
- Correlation-ID sirve para trazabilidad; no es una Idempotency-Key.
"""

import logging
import re
import time
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.infrastructure.logging import correlation_id_var

CORRELATION_ID_HEADER = "X-Correlation-ID"
# Es entrada del cliente y termina en logs y headers: se limita a 128 caracteres
# seguros.
_VALID_ID = re.compile(r"[A-Za-z0-9._-]{1,128}")

logger = logging.getLogger(__name__)


class CorrelationIdMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # lifespan y websocket pasan sin cambios.
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        # Se reutiliza el ID recibido si es válido; si no, se genera un UUID. El token de
        # set() permite restaurar el valor anterior al terminar.
        incoming = Headers(scope=scope).get(CORRELATION_ID_HEADER, "")
        correlation_id = incoming if _VALID_ID.fullmatch(incoming) else str(uuid4())
        token = correlation_id_var.set(correlation_id)
        started_at = time.perf_counter()
        # Se asume 500 hasta que la respuesta indique otro estado.
        status_code = 500
        response_started = False

        # Se envuelve send() para inyectar el header en el mensaje que inicia la respuesta.
        async def send_with_header(message: Message) -> None:
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                MutableHeaders(scope=message)[CORRELATION_ID_HEADER] = correlation_id
            await send(message)

        try:
            await self._app(scope, receive, send_with_header)
        except Exception:
            # Se maneja aquí para que el 500 y su log conserven el ID. Si la
            # respuesta ya empezó, no se puede enviar otra: se relanza.
            logger.exception("Unhandled error")
            if response_started:
                raise
            response = JSONResponse({"detail": "Internal server error"}, 500)
            await response(scope, receive, send_with_header)
        # finally: el request se registra y el contexto se limpia incluso si hubo error.
        finally:
            logger.info(
                "Request completed",
                extra={
                    "method": scope["method"],
                    "path": scope["path"],
                    "status_code": status_code,
                    "duration_ms": round((time.perf_counter() - started_at) * 1000, 2),
                },
            )
            correlation_id_var.reset(token)
