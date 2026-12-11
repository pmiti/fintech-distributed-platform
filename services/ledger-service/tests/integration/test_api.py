"""Tests de integración de la API contra un PostgreSQL real y ya migrado.

RESPONSABILIDAD (tests de integración)
Verificar de punta a punta persistencia, códigos HTTP, concurrencia,
idempotencia por reference_id (tabla ledger_operations) y Correlation-ID. Se omiten si falta TEST_DATABASE_URL. Insertan filas: apuntar a
una base descartable.

POO / SOLID
- D: cada test arma la app con create_app(Settings(...)) y su propia base.
- Polimorfismo: Capture hereda de logging.Handler y sobrescribe emit().

EN LA ENTREVISTA (evidencia del bloqueo, con 25 requests concurrentes)
- Sin FOR UPDATE: los 25 débitos de 10 sobre saldo 100 respondieron 200 (debían
  ser 10) y, tras 25 créditos de 1.00, el saldo fue 2.00 en vez de 25.00.
- Con FOR UPDATE: 10 débitos OK + 15 con 409 y saldo 0.00; créditos = 25.00.

CÓMO CORRERLOS
Usan una base aparte. Desde la raíz, con compose levantado, crearla una sola vez:
    docker compose exec ledger-db createdb -U ledger ledger_test
Luego, desde services/ledger-service:
    export DATABASE_URL=postgresql+asyncpg://ledger:ledger_dev_password@127.0.0.1:5433/ledger_test
    uv run alembic upgrade head
    TEST_DATABASE_URL=$DATABASE_URL uv run pytest
"""

import asyncio
import json
import logging
import os
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from src.api.main import create_app
from src.infrastructure.config import Settings
from src.infrastructure.logging import JsonFormatter

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL not set")


# ASGITransport llama a la app en memoria, sin abrir un servidor HTTP. No ejecuta el
# lifespan, por eso el engine se cierra aquí a mano.
@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    assert DATABASE_URL
    app = create_app(Settings(database_url=DATABASE_URL))
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    await app.state.engine.dispose()


async def create_account(client: AsyncClient, currency: str = "USD") -> str:
    response = await client.post("/accounts", json={"currency": currency})
    assert response.status_code == 201, response.text
    # json() devuelve Any: str() lo convierte al tipo declarado para mypy --strict.
    return str(response.json()["id"])


async def operate(
    client: AsyncClient,
    account_id: str,
    operation: str,
    amount: str,
    currency: str = "USD",
    reference_id: UUID | None = None,
) -> tuple[int, dict[str, Any]]:
    body: dict[str, str] = {"amount": amount, "currency": currency}
    if reference_id is not None:
        body["reference_id"] = str(reference_id)
    response = await client.post(f"/accounts/{account_id}/{operation}", json=body)
    return response.status_code, response.json()


async def balance_of(client: AsyncClient, account_id: str) -> str:
    return str((await client.get(f"/accounts/{account_id}")).json()["balance"])


async def test_health(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "up"}


# El puerto 1 no tiene un PostgreSQL: simula una base caída.
async def test_health_reports_unreachable_database() -> None:
    app = create_app(Settings(database_url="postgresql+asyncpg://x:x@127.0.0.1:1/x"))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        response = await http.get("/health")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "database": "down"}


async def test_create_credit_debit_are_persisted(client: AsyncClient) -> None:
    account_id = await create_account(client)
    assert await balance_of(client, account_id) == "0.00"

    assert (await operate(client, account_id, "credit", "100.50"))[0] == 200
    status, body = await operate(client, account_id, "debit", "40.25")

    assert (status, body["balance"]) == (200, "60.25")
    assert await balance_of(client, account_id) == "60.25"


async def test_largest_amount_is_exact_and_overflow_is_rejected(client: AsyncClient) -> None:
    account_id = await create_account(client)
    maximum = "9999999999999999.99"
    assert (await operate(client, account_id, "credit", maximum))[1]["balance"] == maximum

    assert (await operate(client, account_id, "credit", "0.01"))[0] == 422
    assert await balance_of(client, account_id) == maximum


async def test_unknown_account_is_404(client: AsyncClient) -> None:
    missing = str(uuid4())
    assert (await client.get(f"/accounts/{missing}")).status_code == 404
    assert (await operate(client, missing, "debit", "1.00"))[0] == 404


async def test_insufficient_funds_is_409_and_balance_is_kept(client: AsyncClient) -> None:
    account_id = await create_account(client)
    await operate(client, account_id, "credit", "10.00")

    assert (await operate(client, account_id, "debit", "10.01"))[0] == 409
    assert await balance_of(client, account_id) == "10.00"


@pytest.mark.parametrize(
    ("amount", "currency"),
    [
        ("0", "USD"),
        ("-1.00", "USD"),
        ("1.001", "USD"),  # NUMERIC(18, 2) lo redondearía en silencio
        ("10000000000000000", "USD"),
        ("NaN", "USD"),
        (1.5, "USD"),  # float en JSON
        ("1.00", "EUR"),  # moneda distinta
        ("1.00", "usd"),
    ],
)
async def test_invalid_operation_is_422(
    client: AsyncClient, amount: object, currency: str
) -> None:
    account_id = await create_account(client)
    response = await client.post(
        f"/accounts/{account_id}/credit",
        json={"amount": amount, "currency": currency},
    )
    assert response.status_code == 422, response.text
    assert await balance_of(client, account_id) == "0.00"


async def test_raw_nan_literal_is_422(client: AsyncClient) -> None:
    response = await client.post(
        f"/accounts/{uuid4()}/credit",
        content='{"amount": NaN, "currency": "USD"}',
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422


async def test_concurrent_debits_never_overdraw(client: AsyncClient) -> None:
    """Sin SELECT ... FOR UPDATE, los débitos concurrentes leen el mismo saldo."""
    # asyncio.gather lanza los 25 requests a la vez; cada uno usa su propia sesión.
    account_id = await create_account(client)
    await operate(client, account_id, "credit", "100.00")

    results = await asyncio.gather(
        *(operate(client, account_id, "debit", "10.00") for _ in range(25))
    )

    statuses = [status for status, _ in results]
    assert statuses.count(200) == 10
    assert statuses.count(409) == 15
    assert await balance_of(client, account_id) == "0.00"


async def test_concurrent_credits_are_not_lost(client: AsyncClient) -> None:
    account_id = await create_account(client)

    await asyncio.gather(*(operate(client, account_id, "credit", "1.00") for _ in range(25)))

    assert await balance_of(client, account_id) == "25.00"


async def test_correlation_id_is_echoed(client: AsyncClient) -> None:
    response = await client.get("/health", headers={"X-Correlation-ID": "abc-123"})
    assert response.headers["X-Correlation-ID"] == "abc-123"


@pytest.mark.parametrize("headers", [{}, {"X-Correlation-ID": "bad id!" * 40}])
async def test_correlation_id_is_generated(
    client: AsyncClient, headers: dict[str, str]
) -> None:
    response = await client.get(f"/accounts/{uuid4()}", headers=headers)
    assert UUID(response.headers["X-Correlation-ID"])


async def test_request_log_is_json_with_correlation_id(client: AsyncClient) -> None:
    lines: list[str] = []

    class Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            lines.append(self.format(record))

    handler = Capture()
    handler.setFormatter(JsonFormatter("ledger-service"))
    logger = logging.getLogger("src.api.middleware")
    logger.addHandler(handler)
    try:
        await client.get("/health", headers={"X-Correlation-ID": "log-test"})
    finally:
        logger.removeHandler(handler)

    entry = json.loads(lines[-1])
    assert entry["correlation_id"] == "log-test"
    assert (entry["path"], entry["status_code"]) == ("/health", 200)


# --- Idempotencia por reference_id (tabla ledger_operations) -----------------
@pytest.mark.parametrize(("operation", "expected"), [("credit", "150.00"), ("debit", "50.00")])
async def test_retry_with_same_reference_id_does_not_duplicate(
    client: AsyncClient, operation: str, expected: str
) -> None:
    account_id = await create_account(client)
    await operate(client, account_id, "credit", "100.00")
    reference_id = uuid4()

    first = await operate(client, account_id, operation, "50.00", reference_id=reference_id)
    retry = await operate(client, account_id, operation, "50.00", reference_id=reference_id)

    assert first[0] == retry[0] == 200
    assert retry[1]["balance"] == expected
    assert await balance_of(client, account_id) == expected


async def test_concurrent_retries_with_same_reference_id_apply_once(
    client: AsyncClient,
) -> None:
    account_id = await create_account(client)
    await operate(client, account_id, "credit", "100.00")
    reference_id = uuid4()

    results = await asyncio.gather(
        *(operate(client, account_id, "debit", "10.00", reference_id=reference_id) for _ in range(10))
    )

    assert [status for status, _ in results] == [200] * 10
    assert await balance_of(client, account_id) == "90.00"


async def test_reference_id_reuse_with_other_amount_is_409(client: AsyncClient) -> None:
    account_id = await create_account(client)
    reference_id = uuid4()
    await operate(client, account_id, "credit", "10.00", reference_id=reference_id)

    status, _ = await operate(client, account_id, "credit", "11.00", reference_id=reference_id)

    assert status == 409
    assert await balance_of(client, account_id) == "10.00"


async def test_reference_id_reuse_with_other_account_is_409(client: AsyncClient) -> None:
    first, second = await create_account(client), await create_account(client)
    reference_id = uuid4()
    await operate(client, first, "credit", "10.00", reference_id=reference_id)

    status, _ = await operate(client, second, "credit", "10.00", reference_id=reference_id)

    assert status == 409
    assert await balance_of(client, second) == "0.00"


async def test_reference_id_reuse_with_other_operation_is_409(client: AsyncClient) -> None:
    account_id = await create_account(client)
    reference_id = uuid4()
    await operate(client, account_id, "credit", "10.00", reference_id=reference_id)

    status, _ = await operate(client, account_id, "debit", "10.00", reference_id=reference_id)

    assert status == 409
    assert await balance_of(client, account_id) == "10.00"


async def test_invalid_reference_id_is_422(client: AsyncClient) -> None:
    account_id = await create_account(client)
    response = await client.post(
        f"/accounts/{account_id}/credit",
        json={"amount": "1.00", "currency": "USD", "reference_id": "not-a-uuid"},
    )
    assert response.status_code == 422
