"""Composition root: construye la app FastAPI y conecta sus dependencias.

Se ejecuta con: uvicorn --factory src.api.main:create_app

RESPONSABILIDAD (capa: api)
Crear las implementaciones concretas (PostgreSQL, cliente HTTP del ledger) y
conectarlas. Es el único módulo que sabe qué clases concretas se usan.

POO / SOLID (mapa del servicio, con ejemplos)
- S: capas separadas: router (routes.py), casos de uso (use_cases.py), repositorio y
  gateway (infrastructure).
- O: el mapeo de errores se extiende en un solo lugar (errors.py).
- L: PostgresPaymentRepository, HttpLedgerGateway y RedisIdempotencyLock sustituyen a
  sus fakes en memoria sin tocar los casos de uso; sin REDIS_URL se usa
  NullIdempotencyLock (el servicio funciona igual, sin lock).
- I: protocolos pequeños: PaymentRepository, LedgerGateway e IdempotencyLock.
- D: los casos de uso dependen de los protocolos; aquí se inyectan las concretas.
- Factory: create_app() permite que importar el módulo no exija variables de
  entorno y que cada test cree su app con su propia configuración y su propio
  transport HTTP falso para el ledger.

FLUJO DE UN REQUEST
middleware (Correlation-ID) -> router (valida con Pydantic) -> CreatePaymentUseCase ->
IdempotencyLock (Redis: un segundo request con la misma clave recibe 409 mientras el
primero procesa) -> PostgresPaymentRepository (una transacción corta por save/lectura: el PENDING se
confirma antes del ledger) + HttpLedgerGateway (que reenvía X-Correlation-ID al
ledger) -> estado final confirmado en otra transacción -> evento (hoy solo al log) ->
respuesta.

CICLO DE VIDA
El engine, el httpx.AsyncClient y (si hay REDIS_URL) el cliente de Redis se crean aquí (no
abren conexiones hasta usarse) y se comparten entre requests: el pool de cada uno se reutiliza. El lifespan los cierra
al apagar. Con httpx.ASGITransport (tests) el lifespan no corre: el test los cierra.

NOTAS
"No uso un framework de DI aparte: me alcanza con closures dentro de la factory. El
ledger_transport opcional es la costura de pruebas: en los tests el ledger es un
httpx.MockTransport, con el HttpLedgerGateway real y sin red".
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from redis.asyncio import Redis

from src.api.errors import register_exception_handlers
from src.api.middleware import CorrelationIdMiddleware
from src.api.routes import create_router
from src.application.use_cases import (
    CreatePaymentUseCase,
    GetPaymentUseCase,
    PaymentUseCases,
)
from src.domain.repositories import IdempotencyLock
from src.infrastructure.config import Settings, get_settings
from src.infrastructure.database import (
    create_engine,
    create_session_factory,
    is_database_available,
)
from src.infrastructure.event_publisher import LoggingPaymentEventPublisher
from src.infrastructure.http_ledger_gateway import HttpLedgerGateway, RetryPolicy
from src.infrastructure.idempotency_lock import NullIdempotencyLock, RedisIdempotencyLock
from src.infrastructure.logging import configure_logging
from src.infrastructure.postgres_repository import PostgresPaymentRepository


def create_app(
    settings: Settings | None = None,
    ledger_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.service_name, settings.log_level)
    engine = create_engine(settings)
    session_factory = create_session_factory(engine)
    # base_url y timeout se fijan una vez; el gateway solo agrega la ruta. Con
    # transport=None httpx usa su transporte de red normal.
    ledger_client = httpx.AsyncClient(
        base_url=settings.ledger_service_url,
        timeout=settings.ledger_timeout_seconds,
        transport=ledger_transport,
    )
    ledger = HttpLedgerGateway(ledger_client, RetryPolicy.from_settings(settings))

    # Redis es opcional. Los timeouts cortos del cliente hacen que un Redis caído demore
    # poco cada request (el lock es fail-open: ver RedisIdempotencyLock).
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

    # El repositorio recibe la fábrica y abre una transacción corta por operación: los
    # casos de uso son stateless y se comparten entre requests.
    repository = PostgresPaymentRepository(session_factory)
    use_cases = PaymentUseCases(
        create=CreatePaymentUseCase(repository, ledger, lock, LoggingPaymentEventPublisher()),
        get=GetPaymentUseCase(repository),
    )

    async def check_database() -> bool:
        return await is_database_available(engine, settings.health_check_timeout_seconds)

    # lifespan: lo posterior a yield cierra los recursos al apagar.
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await ledger_client.aclose()
        if redis_client is not None:
            await redis_client.aclose()
        await engine.dispose()

    app = FastAPI(title=settings.service_name, lifespan=lifespan)
    app.state.engine = engine
    app.state.ledger_client = ledger_client
    app.state.redis_client = redis_client
    # Se ensamblan middleware, manejadores de error y rutas.
    app.add_middleware(CorrelationIdMiddleware)
    register_exception_handlers(app)
    app.include_router(create_router(use_cases, check_database))
    return app
