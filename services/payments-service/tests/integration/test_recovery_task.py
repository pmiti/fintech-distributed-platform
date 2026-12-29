"""Tests de integración de la tarea periódica de Celery (infrastructure/celery_app.py).

RESPONSABILIDAD (tests de integración)
Ejecutar la tarea de forma síncrona (task.apply(), sin broker ni worker) contra
PostgreSQL real (payments_test), Redis real si está TEST_REDIS_URL y un ledger simulado:
recupera un PENDING viejo y saltea uno cuyo lock tiene otro proceso. También comprueba la
programación de Beat y que sin broker no se construye la app. Se omiten si falta
TEST_DATABASE_URL. Vacían la tabla: apuntar a una base descartable.

POO / SOLID
- D: create_celery_app() recibe Settings y el transport del ledger; se inyecta un
  httpx.MockTransport y corren el repositorio, el lock y el gateway reales.

NOTAS
"Pruebo la tarea real sin levantar un worker: apply() la ejecuta en el proceso". Límite:
no cubre el broker ni a Beat publicando; eso se verifica a mano con docker compose.
La tarea usa asyncio.run(), por eso se la llama desde otro hilo (asyncio.to_thread): el
hilo del test ya tiene un event loop.
"""

import asyncio
import os
from uuid import uuid4

import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from src.domain.entities import PaymentStatus
from src.infrastructure.celery_app import RECOVERY_TASK_NAME, create_celery_app
from src.infrastructure.config import Settings
from src.infrastructure.database import create_session_factory
from src.infrastructure.idempotency_lock import RedisIdempotencyLock
from src.infrastructure.postgres_repository import PostgresPaymentRepository
from tests.integration.test_payments_api import FakeLedgerService
from tests.integration.test_recover_pending_command import (
    DATABASE_URL,
    age_payment,
    crash_after_debit,
    engine,  # noqa: F401  (fixture reutilizada: vacía la tabla)
)

REDIS_URL = os.getenv("TEST_REDIS_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL not set")


def settings() -> Settings:
    assert DATABASE_URL
    return Settings(
        database_url=DATABASE_URL,
        ledger_service_url="http://ledger.test",
        redis_url=REDIS_URL,
        # No se conecta: apply() no usa el broker.
        celery_broker_url="memory://",
        recovery_interval_seconds=30,
    )


async def run_task(ledger: FakeLedgerService) -> dict[str, int]:
    app = create_celery_app(settings(), httpx.MockTransport(ledger))
    task = app.tasks[RECOVERY_TASK_NAME]
    outcome = await asyncio.to_thread(task.apply)
    result: dict[str, int] = outcome.get()
    return result


async def status_of(db: AsyncEngine, key: str) -> PaymentStatus:
    repository = PostgresPaymentRepository(create_session_factory(db))
    payment = await repository.get_by_idempotency_key(key)
    assert payment is not None
    return payment.status


async def test_task_recovers_an_old_pending_payment(engine: AsyncEngine) -> None:  # noqa: F811
    key = f"task-{uuid4()}"
    source, destination = uuid4(), uuid4()
    await crash_after_debit(source, destination, key)
    await age_payment(engine, key)
    ledger = FakeLedgerService()

    result = await run_task(ledger)

    assert result == {"found": 1, "resumed": 1, "skipped": 0, "errors": 0}
    assert await status_of(engine, key) is PaymentStatus.COMPLETED
    assert ledger.operations == [("debit", source), ("credit", destination)]


@pytest.mark.skipif(not REDIS_URL, reason="TEST_REDIS_URL not set")
async def test_task_skips_a_payment_locked_elsewhere(engine: AsyncEngine) -> None:  # noqa: F811
    assert REDIS_URL
    key = f"task-{uuid4()}"
    await crash_after_debit(uuid4(), uuid4(), key)
    await age_payment(engine, key)
    client = Redis.from_url(REDIS_URL, decode_responses=True)
    lock = RedisIdempotencyLock(client, ttl_seconds=30)
    token = await lock.acquire(key)
    assert token
    ledger = FakeLedgerService()
    try:
        result = await run_task(ledger)
    finally:
        await lock.release(key, token)
        await client.aclose()

    assert result == {"found": 1, "resumed": 0, "skipped": 1, "errors": 0}
    assert await status_of(engine, key) is PaymentStatus.PENDING
    assert ledger.requests == []


def test_beat_schedules_the_recovery_task() -> None:
    entry = create_celery_app(settings()).conf.beat_schedule["recover-pending-payments"]

    assert entry["task"] == RECOVERY_TASK_NAME
    assert entry["schedule"] == 30.0
    assert entry["options"] == {"expires": 30}


def test_app_requires_a_broker_url() -> None:
    assert DATABASE_URL
    with pytest.raises(ValueError, match="CELERY_BROKER_URL"):
        create_celery_app(Settings(database_url=DATABASE_URL, celery_broker_url=None))
