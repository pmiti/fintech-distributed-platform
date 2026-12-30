"""Armado de dependencias de la recuperación de pagos PENDING.

RESPONSABILIDAD (capa: infrastructure)
Crear las implementaciones concretas (PostgreSQL, cliente HTTP del ledger, lock y publicador), correr
RecoverPendingPaymentsUseCase una vez y cerrar los recursos. Lo usan el comando
(src/recover_pending.py) y la tarea de Celery (celery_app.py).

POO / SOLID
- D: aquí se eligen las clases concretas; el caso de uso solo conoce protocolos.
- S: solo arma y cierra; la lógica de recuperación vive en application.
- Sin POO propia: es una función; no se fuerza una clase.

NOTAS
"El comando y la tarea periódica comparten un único armado: no pueden divergir". Los
recursos se crean y se cierran en cada corrida porque cada una corre en su propio event
loop (asyncio.run) y un pool de conexiones async queda atado al loop que lo creó. Costo:
se abren conexiones nuevas en cada corrida, aceptable para un intervalo de decenas de
segundos.
"""

from datetime import timedelta

import httpx
from redis.asyncio import Redis

from src.application.use_cases import PaymentSaga, RecoverPendingPaymentsUseCase, RecoveryResult
from src.domain.repositories import IdempotencyLock
from src.infrastructure.config import Settings
from src.infrastructure.database import create_engine, create_session_factory
from src.infrastructure.event_publisher import LoggingPaymentEventPublisher
from src.infrastructure.http_ledger_gateway import HttpLedgerGateway, RetryPolicy
from src.infrastructure.idempotency_lock import NullIdempotencyLock, RedisIdempotencyLock
from src.infrastructure.postgres_repository import PostgresPaymentRepository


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
    # El mismo lock (y la misma Redis) que usa la API: así no se reanuda un pago que un
    # request u otra corrida todavía procesa.
    redis_client: Redis | None = None
    lock: IdempotencyLock = NullIdempotencyLock()
    if settings.redis_url:
        redis_client = Redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_connect_timeout=settings.redis_timeout_seconds,
            socket_timeout=settings.redis_timeout_seconds,
        )
        lock = RedisIdempotencyLock(redis_client, settings.idempotency_lock_ttl_seconds)
    try:
        repository = PostgresPaymentRepository(create_session_factory(engine))
        saga = PaymentSaga(
            repository,
            HttpLedgerGateway(ledger_client, RetryPolicy.from_settings(settings)),
            LoggingPaymentEventPublisher(),
        )
        use_case = RecoverPendingPaymentsUseCase(repository, saga, lock)
        return await use_case.execute(older_than, limit)
    finally:
        await ledger_client.aclose()
        if redis_client is not None:
            await redis_client.aclose()
        await engine.dispose()
