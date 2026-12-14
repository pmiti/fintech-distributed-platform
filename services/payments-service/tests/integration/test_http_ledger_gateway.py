"""Tests de HttpLedgerGateway con un ledger simulado (httpx.MockTransport).

RESPONSABILIDAD (tests de integración del cliente HTTP)
Verificar el contrato con el ledger-service sin red: ruta, método y body de debit y
credit, propagación de X-Correlation-ID y traducción de 404/409/422/5xx, timeouts y
errores de red a LedgerOperationError con mensajes seguros. No necesitan PostgreSQL.

POO / SOLID
- L: la fixture anota el gateway con el Protocol LedgerGateway; mypy comprueba que
  HttpLedgerGateway lo cumple.
- D: el gateway recibe un httpx.AsyncClient; el test le inyecta un transport falso.

EN LA ENTREVISTA
"MockTransport ejecuta el cliente httpx real (serialización, headers, excepciones)
y solo reemplaza la red: prueba el adaptador de verdad, sin mocks atados a
implementación. Verifico también que el mensaje de error no filtra el cuerpo de la
respuesta del ledger".

CÓMO CORRERLOS (desde services/payments-service)
    make test-integration
"""

from collections.abc import Callable
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest

from src.domain.exceptions import LedgerOperationError
from src.domain.repositories import LedgerGateway
from src.domain.value_objects import Money
from src.infrastructure.http_ledger_gateway import HttpLedgerGateway
from src.infrastructure.logging import correlation_id_var

ACCOUNT_ID = uuid4()
REFERENCE_ID = uuid4()
AMOUNT = Money(Decimal("10.50"), "USD")
Handler = Callable[[httpx.Request], httpx.Response]


def make_gateway(handler: Handler) -> tuple[LedgerGateway, httpx.AsyncClient]:
    client = httpx.AsyncClient(
        base_url="http://ledger.test", transport=httpx.MockTransport(handler)
    )
    return HttpLedgerGateway(client), client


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
async def test_sends_expected_request_to_ledger(
    seen: list[httpx.Request], operation: str
) -> None:
    gateway, client = make_gateway(recording_handler(seen))
    async with client:
        await getattr(gateway, operation)(ACCOUNT_ID, AMOUNT, REFERENCE_ID)

    assert len(seen) == 1
    request = seen[0]
    assert request.method == "POST"
    assert request.url.path == f"/accounts/{ACCOUNT_ID}/{operation}"
    assert request.read() == (
        b'{"amount":"10.50","currency":"USD","reference_id":"%s"}'
        % str(REFERENCE_ID).encode()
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
        return httpx.Response(
            status_code, json={"detail": "Traceback secret-internal-detail"}
        )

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

