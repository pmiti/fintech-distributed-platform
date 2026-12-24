"""Tests de HttpLedgerGateway con un ledger simulado (httpx.MockTransport).

RESPONSABILIDAD (tests de integración del cliente HTTP)
Verificar el contrato con el ledger-service sin red: ruta, método y body de debit y
credit, propagación de X-Correlation-ID y traducción de 404/409/422/5xx, timeouts y
errores de red a LedgerOperationError con mensajes seguros, y la política de reintentos
(un 5xx, timeout o error de red se reintenta con el mismo reference_id; un 4xx no; los
tiempos de espera respetan el tope del backoff). No necesitan PostgreSQL.

POO / SOLID
- L: la fixture anota el gateway con el Protocol LedgerGateway; mypy comprueba que
  HttpLedgerGateway lo cumple.
- D: el gateway recibe un httpx.AsyncClient; el test le inyecta un transport falso.

NOTAS
"MockTransport ejecuta el cliente httpx real (serialización, headers, excepciones)
y solo reemplaza la red: prueba el adaptador de verdad, sin mocks atados a
implementación. Verifico también que el mensaje de error no filtra el cuerpo de la
respuesta del ledger".

CÓMO CORRERLOS (desde services/payments-service)
    make test-integration
"""

import json
from collections.abc import Callable
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest

from src.domain.exceptions import LedgerOperationError
from src.domain.repositories import LedgerGateway
from src.domain.value_objects import Money
from src.infrastructure.http_ledger_gateway import HttpLedgerGateway, RetryPolicy
from src.infrastructure.logging import correlation_id_var

ACCOUNT_ID = uuid4()
REFERENCE_ID = uuid4()
AMOUNT = Money(Decimal("10.50"), "USD")
Handler = Callable[[httpx.Request], httpx.Response]


# Los tests de traducción de errores no deben reintentar: 1 intento = sin reintentos.
NO_RETRY = RetryPolicy(max_attempts=1)


def make_gateway(
    handler: Handler,
    policy: RetryPolicy = NO_RETRY,
    sleeps: list[float] | None = None,
) -> tuple[LedgerGateway, httpx.AsyncClient]:
    client = httpx.AsyncClient(
        base_url="http://ledger.test", transport=httpx.MockTransport(handler)
    )

    async def fake_sleep(seconds: float) -> None:
        if sleeps is not None:
            sleeps.append(seconds)

    return HttpLedgerGateway(client, policy, fake_sleep), client


# Lista donde el handler registra cada request que "llegó" al ledger simulado.
@pytest.fixture
def seen() -> list[httpx.Request]:
    return []


def recording_handler(seen: list[httpx.Request], status_code: int = 200) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status_code, json={"id": str(ACCOUNT_ID)})

    return handler


@pytest.mark.parametrize("operation", ["debit", "credit"])
async def test_sends_expected_request_to_ledger(seen: list[httpx.Request], operation: str) -> None:
    gateway, client = make_gateway(recording_handler(seen))
    async with client:
        await getattr(gateway, operation)(ACCOUNT_ID, AMOUNT, REFERENCE_ID)

    assert len(seen) == 1
    request = seen[0]
    assert request.method == "POST"
    assert request.url.path == f"/accounts/{ACCOUNT_ID}/{operation}"
    assert request.read() == (
        b'{"amount":"10.50","currency":"USD","reference_id":"%s"}' % str(REFERENCE_ID).encode()
    )


async def test_forwards_current_correlation_id(seen: list[httpx.Request]) -> None:
    gateway, client = make_gateway(recording_handler(seen))
    token = correlation_id_var.set("corr-123")
    try:
        async with client:
            await gateway.debit(ACCOUNT_ID, AMOUNT, REFERENCE_ID)
    finally:
        correlation_id_var.reset(token)

    assert seen[0].headers["X-Correlation-ID"] == "corr-123"


async def test_omits_correlation_header_when_there_is_no_request_context(
    seen: list[httpx.Request],
) -> None:
    gateway, client = make_gateway(recording_handler(seen))
    async with client:
        await gateway.credit(ACCOUNT_ID, AMOUNT, REFERENCE_ID)

    assert "X-Correlation-ID" not in seen[0].headers


@pytest.mark.parametrize(
    ("status_code", "expected"),
    [
        (404, "account not found (HTTP 404)"),
        (409, "operation rejected (HTTP 409)"),
        (422, "request not accepted (HTTP 422)"),
        (500, "ledger unavailable (HTTP 500)"),
        (503, "ledger unavailable (HTTP 503)"),
        (401, "unexpected response (HTTP 401)"),
    ],
)
@pytest.mark.parametrize("operation", ["debit", "credit"])
async def test_translates_error_responses_without_leaking_the_body(
    status_code: int, expected: str, operation: str
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json={"detail": "Traceback secret-internal-detail"})

    gateway, client = make_gateway(handler)
    async with client:
        with pytest.raises(LedgerOperationError) as raised:
            await getattr(gateway, operation)(ACCOUNT_ID, AMOUNT, REFERENCE_ID)

    message = str(raised.value)
    assert message == f"Ledger {operation} failed: {expected}"
    assert "secret-internal-detail" not in message


async def test_translates_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow ledger at http://internal-host", request=request)

    gateway, client = make_gateway(handler)
    async with client:
        with pytest.raises(LedgerOperationError) as raised:
            await gateway.debit(ACCOUNT_ID, AMOUNT, REFERENCE_ID)

    assert str(raised.value) == "Ledger debit timed out"
    assert "internal-host" not in str(raised.value)


async def test_translates_network_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused by 10.0.0.5", request=request)

    gateway, client = make_gateway(handler)
    async with client:
        with pytest.raises(LedgerOperationError) as raised:
            await gateway.credit(ACCOUNT_ID, AMOUNT, REFERENCE_ID)

    assert str(raised.value) == "Ledger credit unreachable"
    assert "10.0.0.5" not in str(raised.value)


# --- Reintentos ------------------------------------------------------------------
RETRY = RetryPolicy(max_attempts=3, base_delay_seconds=1.0, max_delay_seconds=3.0)


def sequence_handler(seen: list[httpx.Request], outcomes: list[int | Exception]) -> Handler:
    """Responde en orden: un int es un código HTTP y una excepción se lanza."""
    remaining = list(outcomes)

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        outcome = remaining.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return httpx.Response(outcome, json={"id": str(ACCOUNT_ID)})

    return handler


@pytest.mark.parametrize("operation", ["debit", "credit"])
async def test_503_followed_by_200_succeeds_resending_the_same_reference_id(
    seen: list[httpx.Request], operation: str
) -> None:
    sleeps: list[float] = []
    gateway, client = make_gateway(sequence_handler(seen, [503, 200]), RETRY, sleeps)
    async with client:
        await getattr(gateway, operation)(ACCOUNT_ID, AMOUNT, REFERENCE_ID)

    assert len(seen) == 2
    assert [json.loads(request.read())["reference_id"] for request in seen] == [
        str(REFERENCE_ID),
        str(REFERENCE_ID),
    ]
    assert len(sleeps) == 1


@pytest.mark.parametrize("failure", ["timeout", "network"])
async def test_timeout_and_network_error_are_retried(
    seen: list[httpx.Request], failure: str
) -> None:
    request = httpx.Request("POST", "http://ledger.test")
    error: Exception = (
        httpx.ReadTimeout("slow", request=request)
        if failure == "timeout"
        else httpx.ConnectError("refused", request=request)
    )
    gateway, client = make_gateway(sequence_handler(seen, [error, 200]), RETRY, [])
    async with client:
        await gateway.debit(ACCOUNT_ID, AMOUNT, REFERENCE_ID)

    assert len(seen) == 2


async def test_gives_up_after_max_attempts_with_the_usual_error(
    seen: list[httpx.Request],
) -> None:
    sleeps: list[float] = []
    gateway, client = make_gateway(sequence_handler(seen, [500, 502, 503]), RETRY, sleeps)
    async with client:
        with pytest.raises(LedgerOperationError) as raised:
            await gateway.debit(ACCOUNT_ID, AMOUNT, REFERENCE_ID)

    assert str(raised.value) == "Ledger debit failed: ledger unavailable (HTTP 503)"
    assert len(seen) == 3  # 3 intentos en total, no 3 reintentos
    assert len(sleeps) == 2  # no se espera después del último intento


@pytest.mark.parametrize("status_code", [401, 404, 409, 422])
async def test_client_errors_are_not_retried(seen: list[httpx.Request], status_code: int) -> None:
    sleeps: list[float] = []
    gateway, client = make_gateway(sequence_handler(seen, [status_code, 200]), RETRY, sleeps)
    async with client:
        with pytest.raises(LedgerOperationError):
            await gateway.debit(ACCOUNT_ID, AMOUNT, REFERENCE_ID)

    assert len(seen) == 1
    assert sleeps == []


# Backoff exponencial con tope: los topes son 1, 2, 3 (4 se recorta a 3) y el jitter
# elige un valor entre 0 y cada tope.
async def test_waits_are_within_the_exponential_cap(seen: list[httpx.Request]) -> None:
    policy = RetryPolicy(max_attempts=4, base_delay_seconds=1.0, max_delay_seconds=3.0)
    sleeps: list[float] = []
    gateway, client = make_gateway(sequence_handler(seen, [500, 500, 500, 500]), policy, sleeps)
    async with client:
        with pytest.raises(LedgerOperationError):
            await gateway.credit(ACCOUNT_ID, AMOUNT, REFERENCE_ID)

    assert len(sleeps) == 3
    for waited, cap in zip(sleeps, [1.0, 2.0, 3.0], strict=True):
        assert 0 <= waited <= cap


@pytest.mark.parametrize(
    "arguments",
    [
        {"max_attempts": 0},
        {"base_delay_seconds": -1.0},
        {"max_delay_seconds": -1.0},
    ],
)
def test_invalid_retry_policy_is_rejected(arguments: dict[str, float]) -> None:
    with pytest.raises(ValueError, match="Invalid retry policy"):
        RetryPolicy(**arguments)  # type: ignore[arg-type]
