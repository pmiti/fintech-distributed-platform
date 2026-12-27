"""Tests unitarios de la traducción de errores de dominio a HTTP.

RESPONSABILIDAD (tests unitarios de la capa api)
Verificar que register_exception_handlers resuelve el código por jerarquía: una
subclase de un error mapeado hereda su código y un DomainError sin mapear termina
en 500.

POO / SOLID
- Herencia: los errores de prueba son subclases del dominio, igual que las que
  agregaría un servicio nuevo.
- O: el comportamiento se extiende con subclases, sin tocar la tabla de errors.py.

NOTAS
"Arma una app FastAPI mínima en memoria con httpx.ASGITransport: no necesita base de
datos ni servidor, así que corre como test unitario".
Precisión: la app de prueba no incluye CorrelationIdMiddleware; con
raise_app_exceptions=False, httpx devuelve el 500 de Starlette en vez de relanzar.
"""

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from src.api.errors import register_exception_handlers
from src.domain.exceptions import (
    DomainError,
    DuplicateIdempotencyKeyError,
    IdempotencyConflictError,
    InvalidAmountError,
    InvalidIdempotencyKeyError,
    LedgerOperationError,
    PaymentNotFoundError,
    RequestInProgressError,
    SameAccountTransferError,
)


class _NotFoundSubtypeError(PaymentNotFoundError):
    """Subclase de un error mapeado (404)."""


class _UnmappedError(DomainError):
    """Error de dominio sin entrada en la tabla."""


def _app_raising(error: Exception) -> FastAPI:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/boom")
    async def boom() -> None:
        raise error

    return app


@pytest.mark.parametrize(
    ("error", "expected_status"),
    [
        (PaymentNotFoundError("missing"), 404),
        (IdempotencyConflictError("key reused"), 409),
        (RequestInProgressError("in progress"), 409),
        (InvalidAmountError("bad amount"), 422),
        (SameAccountTransferError("same account"), 422),
        (InvalidIdempotencyKeyError("blank key"), 422),
        (_NotFoundSubtypeError("subtype"), 404),  # hereda el código
        (_UnmappedError("unmapped"), 500),  # error de programación
        # La saga y la ruta los manejan: si llegaran aquí serían un bug.
        (LedgerOperationError("ledger down"), 500),
        (DuplicateIdempotencyKeyError("duplicate"), 500),
    ],
)
async def test_domain_error_status_follows_hierarchy(
    error: Exception, expected_status: int
) -> None:
    transport = ASGITransport(app=_app_raising(error), raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/boom")
    assert response.status_code == expected_status
