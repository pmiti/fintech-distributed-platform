"""Tests de integración de la API contra un PostgreSQL real.

RESPONSABILIDAD (tests de integración)
Verificar de punta a punta persistencia, códigos HTTP, concurrencia,
idempotencia por reference_id (obligatorio; tabla ledger_operations), que el
historial cuadre con el saldo y Correlation-ID. Se omiten si falta TEST_DATABASE_URL. Insertan filas: apuntar a
una base descartable.

POO / SOLID
- D: cada test arma la app con create_app(Settings(...)) y su propia base.
- Polimorfismo: Capture hereda de logging.Handler y sobrescribe emit().

EN LA ENTREVISTA (evidencia del bloqueo, con 25 requests concurrentes)
- Sin FOR UPDATE: los 25 débitos de 10 sobre saldo 100 respondieron 200 (debían
  ser 10) y, tras 25 créditos de 1.00, el saldo fue 2.00 en vez de 25.00.
- Con FOR UPDATE: 10 débitos OK + 15 con 409 y saldo 0.00; créditos = 25.00.

CÓMO CORRERLOS (desde services/ledger-service, con docker compose up -d ledger-db)
    make test-all
Usan la base aparte ledger_test (la crea docker compose); conftest.py la migra antes
del primer test.
"""

import asyncio
import json
import logging
import os
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from src.api.main import create_app
from src.infrastructure.config import Settings
from src.infrastructure.logging import JsonFormatter

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL not set")


# ASGITransport llama a la app en memoria, sin abrir un servidor HTTP. No ejecuta el
# lifespan, por eso el engine se cierra aquí a mano.
@pytest.fixture
async def app() -> AsyncIterator[FastAPI]:
    assert DATABASE_URL
    application = create_app(Settings(database_url=DATABASE_URL))
    yield application
    await application.state.engine.dispose()


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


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
    # reference_id es obligatorio: si el test no pasa uno, cada movimiento lleva el suyo.
    body = {
        "amount": amount,
        "currency": currency,
        "reference_id": str(reference_id or uuid4()),
    }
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
async def test_invalid_operation_is_422(client: AsyncClient, amount: object, currency: str) -> None:
    account_id = await create_account(client)
    response = await client.post(
        f"/accounts/{account_id}/credit",
        json={"amount": amount, "currency": currency, "reference_id": str(uuid4())},
    )
    assert response.status_code == 422, response.text
    assert await balance_of(client, account_id) == "0.00"


async def test_raw_nan_literal_is_422(client: AsyncClient) -> None:
    response = await client.post(
        f"/accounts/{uuid4()}/credit",
        content=f'{{"amount": NaN, "currency": "USD", "reference_id": "{uuid4()}"}}',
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
async def test_correlation_id_is_generated(client: AsyncClient, headers: dict[str, str]) -> None:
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
        *(
            operate(client, account_id, "debit", "10.00", reference_id=reference_id)
            for _ in range(10)
        )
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


async def test_concurrent_reuse_of_reference_id_across_accounts_is_409(
    client: AsyncClient,
) -> None:
    # Cada request bloquea su propia cuenta (FOR UPDATE), así que no se esperan entre
    # sí y ninguno ve la operación del otro: la carrera se resuelve en el UNIQUE de
    # ledger_operations. Con 10 cuentas la colisión ocurre casi siempre.
    accounts = [await create_account(client) for _ in range(10)]
    reference_id = uuid4()

    results = await asyncio.gather(
        *(operate(client, a, "credit", "10.00", reference_id=reference_id) for a in accounts)
    )

    statuses = sorted(status for status, _ in results)
    assert statuses == [200] + [409] * 9
    # Sin efectos parciales: solo una cuenta recibió el crédito.
    balances = sorted([await balance_of(client, a) for a in accounts])
    assert balances == ["0.00"] * 9 + ["10.00"]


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


# --- reference_id obligatorio ---------------------------------------------------
# Sin reference_id (o con null) no se puede identificar el movimiento: 422 y el saldo
# queda intacto. Antes de este cambio esa llamada se aceptaba y no dejaba historial.
@pytest.mark.parametrize("operation", ["credit", "debit"])
@pytest.mark.parametrize("extra", [{}, {"reference_id": None}], ids=["missing", "null"])
async def test_missing_reference_id_is_422(
    client: AsyncClient, operation: str, extra: dict[str, None]
) -> None:
    account_id = await create_account(client)
    await operate(client, account_id, "credit", "10.00")

    response = await client.post(
        f"/accounts/{account_id}/{operation}",
        json={"amount": "1.00", "currency": "USD", **extra},
    )

    assert response.status_code == 422, response.text
    assert [item["loc"] for item in response.json()["detail"]] == [["body", "reference_id"]]
    assert await balance_of(client, account_id) == "10.00"


# --- El historial cuadra con el saldo -----------------------------------------
async def ledger_history(app: FastAPI, account_id: str) -> tuple[Decimal, Decimal, int]:
    """(SUM(CREDIT) - SUM(DEBIT), accounts.balance, filas) leídos directo de la base."""
    async with app.state.engine.connect() as connection:
        history = (
            await connection.execute(
                text(
                    "SELECT COALESCE(SUM(CASE WHEN operation_type = 'CREDIT' "
                    "THEN amount ELSE -amount END), 0), COUNT(*) "
                    "FROM ledger_operations WHERE account_id = :id"
                ),
                {"id": account_id},
            )
        ).one()
        balance = (
            await connection.execute(
                text("SELECT balance FROM accounts WHERE id = :id"), {"id": account_id}
            )
        ).scalar_one()
    return Decimal(history[0]), Decimal(balance), int(history[1])


async def test_ledger_history_adds_up_to_account_balance(app: FastAPI, client: AsyncClient) -> None:
    account_id = await create_account(client)
    retried = uuid4()

    await operate(client, account_id, "credit", "100.00")
    await operate(client, account_id, "credit", "50.25")
    await operate(client, account_id, "debit", "30.10")
    # Reintentos idénticos: no deben sumar otra fila ni mover el saldo.
    await operate(client, account_id, "credit", "7.77", reference_id=retried)
    await operate(client, account_id, "credit", "7.77", reference_id=retried)
    # Rechazos: ni mueven el saldo ni dejan fila.
    assert (await operate(client, account_id, "debit", "9999.00"))[0] == 409
    assert (await operate(client, account_id, "credit", "1.00", reference_id=retried))[0] == 409
    # Movimientos concurrentes: 10 créditos y 8 débitos distintos.
    await asyncio.gather(
        *(operate(client, account_id, "credit", "2.50") for _ in range(10)),
        *(operate(client, account_id, "debit", "1.25") for _ in range(8)),
    )

    net, balance, rows = await ledger_history(app, account_id)

    # 100 + 50.25 - 30.10 + 7.77 + 10 * 2.50 - 8 * 1.25 = 142.92
    assert balance == Decimal("142.92")
    assert net == balance  # SUM(CREDIT) - SUM(DEBIT) == accounts.balance, exacto
    assert rows == 3 + 1 + 18  # una fila por movimiento aprobado, sin duplicados
    assert await balance_of(client, account_id) == "142.92"
