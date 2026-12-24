"""Comando que reanuda los pagos PENDING huérfanos: python -m src.recover_pending.

RESPONSABILIDAD (punto de entrada; composition root del comando, fuera de la API)
Leer la configuración, armar las dependencias reales (PostgreSQL y el cliente HTTP del
ledger), ejecutar RecoverPendingPaymentsUseCase una vez y terminar con un código de
salida. Es un proceso aparte de la API: no levanta FastAPI. La programación periódica
llega con Celery Beat (Etapa 9), que reutilizará recover_pending().

POO / SOLID
- D: aquí, como en src/api/main.py, se eligen las clases concretas; el caso de uso solo
  conoce los protocolos.
- S: parsear argumentos (main), armar y correr el caso de uso (recover_pending) están
  separados, así el test de integración llama a recover_pending() sin pasar por argv.
- Sin POO propia: son funciones; no se fuerza una clase.

NOTAS
"Un comando de una sola corrida es fácil de operar (cron, un Job de Kubernetes, a mano)
y de testear. El código de salida 1 si algún pago falló de forma inesperada permite que
el planificador lo detecte y alerte". El umbral evita tocar pagos que otro
request todavía procesa: --older-than-minutes debe ser mayor que el timeout total de
una saga normal.
Límites: no toma ningún lock, así que dos comandos simultáneos pueden reanudar el mismo
pago (el ledger no duplica dinero, pero ambos intentan guardar el estado final). El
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

import httpx

from src.application.use_cases import PaymentSaga, RecoverPendingPaymentsUseCase, RecoveryResult
from src.infrastructure.config import Settings, get_settings
from src.infrastructure.database import create_engine, create_session_factory
from src.infrastructure.http_ledger_gateway import HttpLedgerGateway, RetryPolicy
from src.infrastructure.logging import configure_logging
from src.infrastructure.postgres_repository import PostgresPaymentRepository

logger = logging.getLogger(__name__)


async def recover_pending(
    settings: Settings,
    older_than: timedelta,
    limit: int,
    ledger_transport: httpx.AsyncBaseTransport | None = None,
) -> RecoveryResult:
    engine = create_engine(settings)
    ledger_client = httpx.AsyncClient(
        base_url=settings.ledger_service_url,
        timeout=settings.ledger_timeout_seconds,
        transport=ledger_transport,
    )
    try:
        repository = PostgresPaymentRepository(create_session_factory(engine))
        saga = PaymentSaga(
            repository, HttpLedgerGateway(ledger_client, RetryPolicy.from_settings(settings))
        )
        return await RecoverPendingPaymentsUseCase(repository, saga).execute(older_than, limit)
    finally:
        # Un proceso de una sola corrida debe cerrar sus recursos aunque falle.
        await ledger_client.aclose()
        await engine.dispose()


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
        "Recovery finished: found=%d resumed=%d errors=%d",
        result.found,
        result.resumed,
        result.errors,
    )
    return 1 if result.errors else 0


if __name__ == "__main__":
    sys.exit(main())
