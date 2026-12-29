"""Aplicación Celery: la tarea periódica que recupera pagos PENDING huérfanos.

RESPONSABILIDAD (capa: infrastructure)
Configurar Celery (Redis como broker), registrar la tarea de recuperación y su
programación en Celery Beat. La tarea solo llama a recover_pending(); no tiene lógica de
negocio. Celery es interno de payments-service: no comunica servicios entre sí.

POO / SOLID
- Factory: create_celery_app() recibe Settings, así importar el módulo no exige variables
  de entorno y el test crea su app con su base y un ledger falso (igual que create_app()).
- D: la configuración y el transport del ledger llegan por parámetro.
- S: programar y disparar; reanudar pagos es del caso de uso.
- O: una tarea periódica nueva se agrega sin modificar el caso de uso.

NOTAS
"Beat solo publica un mensaje cada N segundos y el worker lo ejecuta: se pueden escalar
workers sin duplicar la programación (Beat corre una sola instancia)". Decisiones:
- La tarea es síncrona (así son las de Celery) y corre el caso de uso con asyncio.run().
- expires = intervalo: si el worker estuvo caído, los mensajes atrasados se descartan en
  vez de ejecutarse todos juntos.
- Sin backend de resultados: el resultado queda en el log.
- Solapamientos (varios workers, o una corrida más larga que el intervalo): el caso de
  uso toma un lock por pago en Redis; no hace falta un lock de la tarea entera.
- Cada corrida genera su X-Correlation-ID, que llega a los logs y al ledger.
Límites: no hay reintentos de Celery (la próxima corrida vuelve a encontrar lo que quedó
PENDING) ni alerta cuando hay errores, solo el log. Si se pierde el mensaje o Redis se
reinicia, tampoco pasa nada: Beat publica otro.
"""

import asyncio
import logging
from datetime import timedelta
from typing import Any
from uuid import uuid4

import httpx
from celery import Celery, signals

from src.infrastructure.config import Settings
from src.infrastructure.logging import configure_logging, correlation_id_var
from src.infrastructure.recovery import recover_pending

RECOVERY_TASK_NAME = "payments.recover_pending"

logger = logging.getLogger(__name__)


def create_celery_app(
    settings: Settings, ledger_transport: httpx.AsyncBaseTransport | None = None
) -> Celery:
    if not settings.celery_broker_url:
        raise ValueError("CELERY_BROKER_URL is required to run the worker or beat")

    app = Celery("payments-service", broker=settings.celery_broker_url, set_as_current=False)
    app.conf.update(
        task_ignore_result=True,
        broker_connection_retry_on_startup=True,
        # Los print y warnings no se redirigen al logging: ya se emite JSON.
        worker_redirect_stdouts=False,
        beat_schedule={
            "recover-pending-payments": {
                "task": RECOVERY_TASK_NAME,
                "schedule": float(settings.recovery_interval_seconds),
                "options": {"expires": settings.recovery_interval_seconds},
            }
        },
    )

    # shared=False: la tarea es solo de esta app. Compartida (el valor por defecto), otra
    # app reutilizaría la primera registrada, con su configuración.
    @app.task(name=RECOVERY_TASK_NAME, shared=False)
    def recover_pending_task() -> dict[str, int]:
        token = correlation_id_var.set(str(uuid4()))
        try:
            result = asyncio.run(
                recover_pending(
                    settings,
                    timedelta(minutes=settings.recovery_older_than_minutes),
                    settings.recovery_batch_size,
                    ledger_transport,
                )
            )
            logger.info(
                "Recovery finished: found=%d resumed=%d skipped=%d errors=%d",
                result.found,
                result.resumed,
                result.skipped,
                result.errors,
            )
        finally:
            correlation_id_var.reset(token)
        return {
            "found": result.found,
            "resumed": result.resumed,
            "skipped": result.skipped,
            "errors": result.errors,
        }

    return app


# Conectar setup_logging evita que Celery reemplace los handlers: worker y beat emiten el
# mismo JSON que la API.
def use_json_logging(settings: Settings) -> None:
    def setup(**_: Any) -> None:
        configure_logging(settings.service_name, settings.log_level)

    signals.setup_logging.connect(setup, weak=False)
