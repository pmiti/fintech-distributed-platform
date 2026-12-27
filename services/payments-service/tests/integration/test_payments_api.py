"""Tests de integración de la API de pagos: PostgreSQL real + ledger simulado.

RESPONSABILIDAD (tests de integración)
Verificar de punta a punta POST /api/v1/payments y GET /api/v1/payments/{id}:
persistencia real en payments_test, códigos HTTP, idempotencia (también ante dos
requests concurrentes), saga con compensación, validación de Idempotency-Key y
propagación de X-Correlation-ID hacia el ledger. El ledger es un FakeLedgerService
detrás de httpx.MockTransport: el HttpLedgerGateway real corre, sin red. Se omiten si
falta TEST_DATABASE_URL (y los del lock, si falta TEST_REDIS_URL). Vacían e insertan filas: apuntar a una base descartable.

POO / SOLID
- D: cada test arma la app con create_app(Settings(...), ledger_transport=...) y su
  propia base y su propio ledger simulado.
- L: el ledger simulado sustituye al real porque habla el mismo contrato HTTP.

NOTAS
"El test de concurrencia dispara dos POST simultáneos con la misma clave: el UNIQUE
de la base serializa las inserciones, el perdedor reintenta y recibe el pago del
ganador. Resultado esperado: un 201, un 200, el mismo id y UNA sola pareja
débito/crédito en el ledger".

CÓMO CORRERLOS (desde services/payments-service, con payments-db levantada)
    make test-integration
conftest.py migra payments_test antes del primer test.
"""

import asyncio
import json
import os
import re
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4, uuid5

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from src.api.main import create_app
from src.infrastructure.config import Settings

REDIS_URL = os.getenv("TEST_REDIS_URL")
DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL not set")

_LEDGER_PATH = re.compile(r"^/accounts/(?P<account>[^/]+)/(?P<operation>debit|credit)$")


class ProcessCrash(Exception):
    """Simula la caída del proceso: no es un LedgerOperationError, así que la saga no la captura."""


class FakeLedgerService:
    """Ledger simulado: registra cada request y responde 200 salvo que se configure."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        # (operación, cuenta) -> código HTTP a devolver en vez de 200.
        self.failures: dict[tuple[str, UUID], int] = {}
        # (operación, cuenta) en las que el proceso "cae": lanza una excepción que no es
        # de ledger, como un OOM o un kill a mitad de la saga.
        self.crashes: set[tuple[str, UUID]] = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        match = _LEDGER_PATH.match(request.url.path)
        assert match, f"unexpected ledger path {request.url.path}"
        key = (match["operation"], UUID(match["account"]))
        if key in self.crashes:
            raise ProcessCrash("simulated crash")
        return httpx.Response(self.failures.get(key, 200), json={"detail": "ledger"})

    @property
    def operations(self) -> list[tuple[str, UUID]]:
        """Secuencia (operación, cuenta) tal como llegó al ledger."""
        result = []
        for request in self.requests:
            match = _LEDGER_PATH.match(request.url.path)
            assert match
            result.append((match["operation"], UUID(match["account"])))
        return result


@pytest.fixture
def ledger() -> FakeLedgerService:
    return FakeLedgerService()


@pytest.fixture
async def client(ledger: FakeLedgerService) -> AsyncIterator[AsyncClient]:
    assert DATABASE_URL
    app = create_app(
        Settings(
            database_url=DATABASE_URL,
            ledger_service_url="http://ledger.test",
            # Estos tests miden la saga, no los reintentos (ver test_http_ledger_gateway).
            ledger_retry_max_attempts=1,
            # Sin Redis casi todo el archivo; los tests del lock usan locked_client.
            redis_url=None,
        ),
        ledger_transport=httpx.MockTransport(ledger),
    )
    # Base descartable: se vacía la tabla para que cada test parta de cero.
    async with app.state.engine.begin() as connection:
        await connection.execute(text("TRUNCATE TABLE payments"))
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    # ASGITransport no ejecuta el lifespan: se cierran los recursos a mano.
    await app.state.ledger_client.aclose()
    await app.state.engine.dispose()


def body(source: UUID, destination: UUID, amount: str = "100.00", **extra: Any) -> dict[str, Any]:
    return {
        "source_account_id": str(source),
        "destination_account_id": str(destination),
        "amount": amount,
        **extra,
    }


def httpx_request_json(request: httpx.Request) -> dict[str, Any]:
    parsed: dict[str, Any] = json.loads(request.read())
    return parsed


async def post_payment(
    client: AsyncClient, payload: dict[str, Any], key: str | None = "key-1"
) -> httpx.Response:
    headers = {} if key is None else {"Idempotency-Key": key}
    return await client.post("/api/v1/payments", json=payload, headers=headers)


# --- Creación ------------------------------------------------------------------
async def test_creates_completed_payment(client: AsyncClient, ledger: FakeLedgerService) -> None:
    source, destination = uuid4(), uuid4()
    response = await post_payment(client, body(source, destination, "100.5"))

    assert response.status_code == 201, response.text
    data = response.json()
    assert data["status"] == "COMPLETED"
    assert data["idempotency_key"] == "key-1"
    assert data["source_account_id"] == str(source)
    assert data["destination_account_id"] == str(destination)
    assert data["amount"] == "100.50"
    assert data["currency"] == "USD"  # valor por defecto
    assert data["failure_reason"] is None
    # Un débito al origen y un crédito al destino, con reference_id determinístico.
    assert ledger.operations == [("debit", source), ("credit", destination)]
    payment_id = UUID(data["id"])
    sent = [httpx_request_json(request)["reference_id"] for request in ledger.requests]
    assert sent == [str(uuid5(payment_id, "debit")), str(uuid5(payment_id, "credit"))]


async def test_forwards_correlation_id_to_ledger_and_returns_it(
    client: AsyncClient, ledger: FakeLedgerService
) -> None:
    response = await client.post(
        "/api/v1/payments",
        json=body(uuid4(), uuid4()),
        headers={"Idempotency-Key": "key-corr", "X-Correlation-ID": "trace-abc-1"},
    )

    assert response.status_code == 201
    assert response.headers["X-Correlation-ID"] == "trace-abc-1"
    assert {r.headers["X-Correlation-ID"] for r in ledger.requests} == {"trace-abc-1"}


async def test_generates_correlation_id_when_missing(
    client: AsyncClient, ledger: FakeLedgerService
) -> None:
    response = await post_payment(client, body(uuid4(), uuid4()))

    generated = response.headers["X-Correlation-ID"]
    assert UUID(generated).version == 4
    assert {r.headers["X-Correlation-ID"] for r in ledger.requests} == {generated}


# --- Idempotencia --------------------------------------------------------------
async def test_retry_with_same_key_returns_200_without_calling_ledger_again(
    client: AsyncClient, ledger: FakeLedgerService
) -> None:
    payload = body(uuid4(), uuid4())
    first = await post_payment(client, payload)
    calls_after_first = len(ledger.requests)

    second = await post_payment(client, payload)

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json() == first.json()
    assert len(ledger.requests) == calls_after_first == 2


async def test_same_key_with_different_data_returns_409(
    client: AsyncClient, ledger: FakeLedgerService
) -> None:
    source, destination = uuid4(), uuid4()
    await post_payment(client, body(source, destination, "100.00"))
    calls_after_first = len(ledger.requests)

    response = await post_payment(client, body(source, destination, "200.00"))

    assert response.status_code == 409
    assert len(ledger.requests) == calls_after_first


async def test_concurrent_requests_with_same_key_create_one_payment(
    client: AsyncClient, ledger: FakeLedgerService
) -> None:
    payload = body(uuid4(), uuid4())

    responses = await asyncio.gather(
        *(post_payment(client, payload, key="key-race") for _ in range(5))
    )

    statuses = sorted(response.status_code for response in responses)
    assert statuses == [200, 200, 200, 200, 201]  # nunca un 500
    assert len({response.json()["id"] for response in responses}) == 1
    assert len(ledger.requests) == 2  # un solo débito y un solo crédito


async def test_concurrent_requests_with_same_key_and_different_data_conflict(
    client: AsyncClient,
) -> None:
    source, destination = uuid4(), uuid4()

    responses = await asyncio.gather(
        post_payment(client, body(source, destination, "10.00"), key="key-race-2"),
        post_payment(client, body(source, destination, "20.00"), key="key-race-2"),
    )

    assert sorted(response.status_code for response in responses) == [201, 409]


# --- Saga ------------------------------------------------------------------------
async def test_debit_failure_returns_201_with_failed_status(
    client: AsyncClient, ledger: FakeLedgerService
) -> None:
    source, destination = uuid4(), uuid4()
    ledger.failures[("debit", source)] = 409

    response = await post_payment(client, body(source, destination))

    assert response.status_code == 201  # la orden se creó y quedó persistida
    data = response.json()
    assert data["status"] == "FAILED"
    assert data["failure_reason"] == "Ledger debit failed: operation rejected (HTTP 409)"
    assert ledger.operations == [("debit", source)]  # no se intentó el crédito


async def test_credit_failure_is_compensated(
    client: AsyncClient, ledger: FakeLedgerService
) -> None:
    source, destination = uuid4(), uuid4()
    ledger.failures[("credit", destination)] = 500

    response = await post_payment(client, body(source, destination))

    assert response.status_code == 201
    data = response.json()
    assert data["status"] == "COMPENSATED"
    assert "Credit failed" in data["failure_reason"]
    assert ledger.operations == [
        ("debit", source),
        ("credit", destination),  # el que falló
        ("credit", source),  # la compensación
    ]
    payment_id = UUID(data["id"])
    last = httpx_request_json(ledger.requests[-1])
    assert last["reference_id"] == str(uuid5(payment_id, "compensate"))


# --- Durabilidad del PENDING -----------------------------------------------------
# Antes de la Etapa 4 todo corría en UNA transacción: una caída tras el débito hacía
# rollback del PENDING y el débito quedaba sin rastro. Ahora el PENDING ya está
# confirmado cuando se llama al ledger.
async def test_pending_payment_survives_a_crash_after_the_debit(
    client: AsyncClient, ledger: FakeLedgerService
) -> None:
    source, destination = uuid4(), uuid4()
    ledger.crashes.add(("credit", destination))

    # Una excepción inesperada llega al handler genérico: 500, sin tocar el estado.
    response = await post_payment(client, body(source, destination), key="key-crash")

    assert response.status_code == 500
    # El débito se hizo y el proceso cayó al intentar el crédito.
    assert ledger.operations == [("debit", source), ("credit", destination)]
    # La excepción no es de ledger: nadie actualizó el estado, pero el PENDING quedó.
    assert DATABASE_URL
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text("SELECT status FROM payments WHERE idempotency_key = 'key-crash'")
            )
            assert result.scalar_one() == "PENDING"
    finally:
        await engine.dispose()


# --- Consulta ------------------------------------------------------------------
async def test_get_returns_persisted_payment(client: AsyncClient) -> None:
    created = (await post_payment(client, body(uuid4(), uuid4()))).json()

    response = await client.get(f"/api/v1/payments/{created['id']}")

    assert response.status_code == 200
    assert response.json() == created


async def test_get_unknown_payment_returns_404(client: AsyncClient) -> None:
    response = await client.get(f"/api/v1/payments/{uuid4()}")
    assert response.status_code == 404


async def test_get_with_malformed_id_returns_422(client: AsyncClient) -> None:
    response = await client.get("/api/v1/payments/not-a-uuid")
    assert response.status_code == 422


# --- Validación ----------------------------------------------------------------
@pytest.mark.parametrize(
    "key",
    [None, "", "   ", "k" * 256],
    ids=["missing", "empty", "blank", "too_long"],
)
async def test_invalid_idempotency_key_returns_422(
    client: AsyncClient, ledger: FakeLedgerService, key: str | None
) -> None:
    response = await post_payment(client, body(uuid4(), uuid4()), key=key)

    assert response.status_code == 422
    assert ledger.requests == []


async def test_same_account_returns_422(client: AsyncClient, ledger: FakeLedgerService) -> None:
    account = uuid4()
    response = await post_payment(client, body(account, account))

    assert response.status_code == 422
    assert ledger.requests == []


@pytest.mark.parametrize(
    "amount",
    ["0", "-5.00", "10.123", "abc", 10.5],
    ids=["zero", "negative", "three_decimals", "not_a_number", "json_float"],
)
async def test_invalid_amount_returns_422(
    client: AsyncClient, ledger: FakeLedgerService, amount: Any
) -> None:
    payload = body(uuid4(), uuid4())
    payload["amount"] = amount

    response = await post_payment(client, payload)

    assert response.status_code == 422
    assert ledger.requests == []


async def test_unknown_field_and_bad_currency_return_422(client: AsyncClient) -> None:
    unknown = await post_payment(client, body(uuid4(), uuid4(), status="COMPLETED"))
    bad_currency = await post_payment(client, body(uuid4(), uuid4(), currency="usd"))

    assert unknown.status_code == 422
    assert bad_currency.status_code == 422


# --- Health ----------------------------------------------------------------------
async def test_health_reports_database_up(client: AsyncClient) -> None:
    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "up"}


# --- Lock de request en curso (Redis real) -----------------------------------------
# Cliente propio para mirar/forzar claves del lock desde el test.
@pytest.fixture
async def redis_probe() -> AsyncIterator[Redis]:
    if not REDIS_URL:
        pytest.skip("TEST_REDIS_URL not set")
    probe = Redis.from_url(REDIS_URL, decode_responses=True)
    yield probe
    await probe.aclose()


# Arma la app con la URL de Redis que se pida y un ledger simulado; limpia al salir.
@asynccontextmanager
async def payments_client(
    ledger_handler: Callable[[httpx.Request], httpx.Response]
    | Callable[[httpx.Request], Coroutine[None, None, httpx.Response]],
    redis_url: str,
) -> AsyncIterator[AsyncClient]:
    assert DATABASE_URL
    app = create_app(
        Settings(
            database_url=DATABASE_URL,
            ledger_service_url="http://ledger.test",
            ledger_retry_max_attempts=1,
            redis_url=redis_url,
            redis_timeout_seconds=0.2,  # un Redis caído demora poco
        ),
        ledger_transport=httpx.MockTransport(ledger_handler),
    )
    async with app.state.engine.begin() as connection:
        await connection.execute(text("TRUNCATE TABLE payments"))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http
    await app.state.redis_client.aclose()
    await app.state.ledger_client.aclose()
    await app.state.engine.dispose()


@pytest.fixture
async def locked_client(ledger: FakeLedgerService) -> AsyncIterator[AsyncClient]:
    if not REDIS_URL:
        pytest.skip("TEST_REDIS_URL not set")
    async with payments_client(ledger, REDIS_URL) as http:
        yield http


class GatedLedger:
    """Ledger que se queda esperando en la primera llamada hasta que el test lo suelta.

    Mantiene un request "a mitad de la saga" (con el lock tomado) todo el tiempo que haga
    falta, sin depender de tiempos: `entered` avisa que ya está adentro y `gate` lo suelta.
    """

    def __init__(self, inner: FakeLedgerService) -> None:
        self.inner = inner
        self.entered = asyncio.Event()
        self.gate = asyncio.Event()

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.entered.set()
        await self.gate.wait()
        return self.inner(request)


async def test_request_in_progress_gets_409_and_does_not_reach_the_ledger(
    locked_client: AsyncClient, ledger: FakeLedgerService, redis_probe: Redis
) -> None:
    key = f"key-{uuid4()}"
    await redis_probe.set(f"idempotency-lock:{key}", "other-request", ex=30)
    try:
        response = await post_payment(locked_client, body(uuid4(), uuid4()), key=key)
    finally:
        await redis_probe.delete(f"idempotency-lock:{key}")

    assert response.status_code == 409
    assert "in progress" in response.json()["detail"]
    assert ledger.requests == []


async def test_lock_is_released_after_the_request(
    locked_client: AsyncClient, redis_probe: Redis
) -> None:
    key = f"key-{uuid4()}"
    source, destination = uuid4(), uuid4()

    first = await post_payment(locked_client, body(source, destination), key=key)
    second = await post_payment(locked_client, body(source, destination), key=key)

    assert first.status_code == 201
    assert second.status_code == 200  # no chocó con un lock olvidado
    assert await redis_probe.get(f"idempotency-lock:{key}") is None


# Dos requests que se superponen de verdad: A queda a mitad de la saga (esperando al
# ledger) y B llega con la misma clave. B recibe 409 sin tocar el ledger; cuando A
# termina, el ledger vio UN solo débito y UN solo crédito.
async def test_overlapping_requests_one_completes_and_the_other_gets_409(
    ledger: FakeLedgerService,
) -> None:
    if not REDIS_URL:
        pytest.skip("TEST_REDIS_URL not set")
    gated = GatedLedger(ledger)
    source, destination = uuid4(), uuid4()
    async with payments_client(gated, REDIS_URL) as client:
        first = asyncio.create_task(post_payment(client, body(source, destination), key="key-race"))
        await asyncio.wait_for(gated.entered.wait(), timeout=5)  # A ya tiene el lock

        second = await post_payment(client, body(source, destination), key="key-race")
        gated.gate.set()
        first_response = await first

    assert second.status_code == 409
    assert "in progress" in second.json()["detail"]
    assert first_response.status_code == 201
    assert first_response.json()["status"] == "COMPLETED"
    assert ledger.operations == [("debit", source), ("credit", destination)]


# Redis caído: el lock es fail-open, el pago se completa igual (PostgreSQL protege).
async def test_payment_completes_when_redis_is_unreachable(ledger: FakeLedgerService) -> None:
    source, destination = uuid4(), uuid4()
    async with payments_client(ledger, "redis://127.0.0.1:1/0") as client:
        response = await post_payment(client, body(source, destination), key="key-no-redis")

    assert response.status_code == 201
    assert response.json()["status"] == "COMPLETED"
    assert ledger.operations == [("debit", source), ("credit", destination)]
