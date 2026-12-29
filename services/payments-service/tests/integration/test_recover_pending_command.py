"""Tests de integración del comando de recuperación (src/recover_pending.py).

RESPONSABILIDAD (tests de integración)
Verificar de punta a punta, contra PostgreSQL real (payments_test) y un ledger simulado,
que el comando reanuda un PENDING huérfano: el ledger recibe los mismos reference_id
que la saga original, el pago queda COMPLETED en la base y una segunda corrida ya no
encuentra nada. También cubre el ciclo completo del caso real: el POST que "cae" tras
el débito deja el PENDING y el comando lo termina. Se omiten si falta TEST_DATABASE_URL.
Vacían e insertan filas: apuntar a una base descartable.

POO / SOLID
- D: recover_pending() recibe la configuración y el transport del ledger; el test
  inyecta httpx.MockTransport, así corren el HttpLedgerGateway y el repositorio reales.

NOTAS
"Reutilizo el crash simulado de la Etapa 4 (ProcessCrash tras el débito) y lo cierro:
POST que cae -> PENDING durable -> comando -> COMPLETED. Eso prueba el ciclo que la
recuperación existe para resolver". Límite: el ledger es simulado y no deduplica; que
el ledger real ignore un débito repetido con el mismo reference_id se cubre en
ledger-service y en la qa-suite (Etapa 18).

CÓMO CORRERLOS (desde services/payments-service, con payments-db levantada)
    make test-integration
"""

import json
import os
from collections.abc import AsyncIterator
from datetime import timedelta
from uuid import UUID, uuid4, uuid5

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from src.api.main import create_app
from src.domain.entities import PaymentStatus
from src.infrastructure.config import Settings
from src.infrastructure.database import create_engine, create_session_factory
from src.infrastructure.postgres_repository import PostgresPaymentRepository
from src.infrastructure.recovery import recover_pending
from tests.integration.test_payments_api import FakeLedgerService, body

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL not set")


@pytest.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    assert DATABASE_URL
    engine = create_engine(Settings(database_url=DATABASE_URL))
    async with engine.begin() as connection:
        await connection.execute(text("TRUNCATE TABLE payments"))
    yield engine
    await engine.dispose()


def settings() -> Settings:
    assert DATABASE_URL
    return Settings(database_url=DATABASE_URL, ledger_service_url="http://ledger.test")


# Envejece el pago en la base: el comando solo toma PENDING más viejos que el umbral.
async def age_payment(engine: AsyncEngine, key: str) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE payments SET created_at = now() - interval '1 hour' "
                "WHERE idempotency_key = :key"
            ),
            {"key": key},
        )


async def crash_after_debit(source: UUID, destination: UUID, key: str) -> None:
    ledger = FakeLedgerService()
    ledger.crashes.add(("credit", destination))
    app = create_app(settings(), ledger_transport=httpx.MockTransport(ledger))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/api/v1/payments", json=body(source, destination), headers={"Idempotency-Key": key}
        )
    assert response.status_code == 500
    await app.state.ledger_client.aclose()
    await app.state.engine.dispose()


async def test_command_completes_a_payment_orphaned_after_the_debit(engine: AsyncEngine) -> None:
    source, destination = uuid4(), uuid4()
    await crash_after_debit(source, destination, "key-orphan")
    await age_payment(engine, "key-orphan")

    ledger = FakeLedgerService()
    result = await recover_pending(
        settings(), timedelta(minutes=5), 100, httpx.MockTransport(ledger)
    )

    assert (result.found, result.resumed, result.errors) == (1, 1, 0)
    repository = PostgresPaymentRepository(create_session_factory(engine))
    payment = await repository.get_by_idempotency_key("key-orphan")
    assert payment is not None
    assert payment.status is PaymentStatus.COMPLETED
    # Se repite el débito y se hace el crédito, con los reference_id de siempre.
    assert ledger.operations == [("debit", source), ("credit", destination)]
    references = [json.loads(request.read())["reference_id"] for request in ledger.requests]
    assert references == [str(uuid5(payment.id, "debit")), str(uuid5(payment.id, "credit"))]


async def test_second_run_finds_nothing_to_recover(engine: AsyncEngine) -> None:
    await crash_after_debit(uuid4(), uuid4(), "key-twice")
    await age_payment(engine, "key-twice")
    transport = httpx.MockTransport(FakeLedgerService())

    await recover_pending(settings(), timedelta(minutes=5), 100, transport)
    second = await recover_pending(settings(), timedelta(minutes=5), 100, transport)

    assert second.found == 0


async def test_recent_pending_payment_is_left_alone(engine: AsyncEngine) -> None:
    await crash_after_debit(uuid4(), uuid4(), "key-recent")  # sin envejecerlo
    ledger = FakeLedgerService()

    result = await recover_pending(
        settings(), timedelta(minutes=5), 100, httpx.MockTransport(ledger)
    )

    assert result.found == 0
    assert ledger.requests == []
