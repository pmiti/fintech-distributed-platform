"""Logs JSON estructurados y correlacionados por request.

RESPONSABILIDAD (capa: infrastructure)
Formatear cada evento como una línea JSON con su correlation_id.

POO / SOLID
- Herencia y polimorfismo: JsonFormatter extiende logging.Formatter y sobrescribe
  format(); logging lo usa como cualquier otro formatter (L).
- S: solo formato y configuración de logs.
- O: se cambia la salida con un formatter, sin tocar las llamadas a logger.

EN LA ENTREVISTA
"Una línea JSON por evento permite filtrar por campo (correlation_id,
status_code) en herramientas de observabilidad".
Es una copia deliberada de la del ledger-service (aún no hay librería compartida): el
mismo formato en ambos servicios permite seguir un correlation_id de punta a punta.
"""

import json
import logging
import sys
from contextvars import ContextVar
from datetime import UTC, datetime

# ContextVar: cada tarea asyncio ve su propio valor, así los requests concurrentes
# no se mezclan. Una global sería un bug y threading.local no sirve, porque muchas
# tareas comparten el mismo hilo.
correlation_id_var: ContextVar[str | None] = ContextVar("correlation_id", default=None)

# Campos opcionales de logger.info(..., extra={...}). Es una lista permitida: solo
# estos se copian al JSON.
# "error" es el nombre de la clase de la excepción (nunca su texto) que registra
# HttpLedgerGateway.
_EXTRA_FIELDS = ("method", "path", "status_code", "duration_ms", "error")


class JsonFormatter(logging.Formatter):
    def __init__(self, service_name: str) -> None:
        super().__init__()
        self._service_name = service_name

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "service": self._service_name,
            "logger": record.name,
            "message": record.getMessage(),
            # Se lee del contexto: quien escribe un log no necesita pasar el ID.
            "correlation_id": correlation_id_var.get(),
        }
        payload.update(
            {key: record.__dict__[key] for key in _EXTRA_FIELDS if key in record.__dict__}
        )
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload)


def configure_logging(service_name: str, level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter(service_name))
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    # Los logs propios de uvicorn también salen por el handler JSON.
    for name in ("uvicorn", "uvicorn.error"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers = []
        uvicorn_logger.propagate = True
