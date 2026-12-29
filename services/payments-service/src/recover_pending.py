"""Comando que reanuda los pagos PENDING huérfanos: python -m src.recover_pending.

RESPONSABILIDAD (punto de entrada; composition root del comando, fuera de la API)
Leer la configuración y los argumentos, correr la recuperación una vez
(infrastructure/recovery.py) y terminar con un código de salida. Es un proceso aparte de
la API: no levanta FastAPI. La corrida periódica la hace Celery Beat (celery_app.py) con
el mismo armado; el comando queda para operar a mano.

POO / SOLID
- D: las clases concretas se eligen en recover_pending(); aquí solo se lee la
  configuración.
- S: parsear argumentos (main) y armar el caso de uso (recover_pending) están separados,
  así el test de integración llama a recover_pending() sin pasar por argv.
- Sin POO propia: son funciones; no se fuerza una clase.

NOTAS
"Un comando de una sola corrida es fácil de operar (cron, un Job de Kubernetes, a mano)
y de testear. El código de salida 1 si algún pago falló de forma inesperada permite que
el planificador lo detecte y alerte". El umbral evita tocar pagos que otro
request todavía procesa: --older-than-minutes debe ser mayor que el timeout total de
una saga normal.
Límites: el lock por pago necesita REDIS_URL; sin ella, dos procesos simultáneos pueden
reanudar el mismo pago (el ledger no duplica dinero). El
código de salida solo refleja errores inesperados: un pago que termina FAILED o
COMPENSATED al reanudar cuenta como reanudado.

USO (desde services/payments-service)
    make recover                                  # umbral 5 min, lote de 100
    uv run python -m src.recover_pending --older-than-minutes 10 --limit 50
"""

import argparse
import asyncio
import logging
import sys
from collections.abc import Sequence
from datetime import timedelta

from src.infrastructure.config import get_settings
from src.infrastructure.logging import configure_logging
from src.infrastructure.recovery import recover_pending

logger = logging.getLogger(__name__)


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be >= 1")
    return number


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Resume orphaned PENDING payments.")
    parser.add_argument(
        "--older-than-minutes",
        type=_positive_int,
        default=5,
        help="only payments PENDING for longer than this are resumed (default: 5)",
    )
    parser.add_argument(
        "--limit", type=_positive_int, default=100, help="max payments per run (default: 100)"
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    configure_logging(settings.service_name, settings.log_level)
    result = asyncio.run(
        recover_pending(settings, timedelta(minutes=args.older_than_minutes), args.limit)
    )
    logger.info(
        "Recovery finished: found=%d resumed=%d skipped=%d errors=%d",
        result.found,
        result.resumed,
        result.skipped,
        result.errors,
    )
    return 1 if result.errors else 0


if __name__ == "__main__":
    sys.exit(main())
