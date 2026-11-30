"""Traducción de errores de dominio y de validación a respuestas HTTP.

RESPONSABILIDAD (capa: api)
Es la única tabla "excepción de dominio -> código HTTP":
404 AccountNotFound | 409 InsufficientFunds, InactiveAccount |
422 InvalidAmount, CurrencyMismatch.

POO / SOLID
- S: centraliza el mapeo; las rutas no necesitan try/except.
- O: para mapear un error nuevo se agrega una entrada a la tabla, sin cambiar el
  handler.

EN LA ENTREVISTA
"409 es un conflicto con el estado actual del recurso; 422 es una entrada que no
se puede procesar. El dominio no conoce ninguno de los dos".
Detalle: la búsqueda usa el tipo exacto; una subclase de un error mapeado no
hereda su código y termina en 500.
"""

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from src.domain.exceptions import (
    AccountNotFoundError,
    CurrencyMismatchError,
    DomainError,
    InactiveAccountError,
    InsufficientFundsError,
    InvalidAmountError,
)

_STATUS_BY_ERROR: dict[type[DomainError], int] = {
    AccountNotFoundError: status.HTTP_404_NOT_FOUND,
    InsufficientFundsError: status.HTTP_409_CONFLICT,
    InactiveAccountError: status.HTTP_409_CONFLICT,
    InvalidAmountError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    CurrencyMismatchError: status.HTTP_422_UNPROCESSABLE_CONTENT,
}


async def _handle_domain_error(_: Request, error: Exception) -> JSONResponse:
    # Un DomainError sin mapear es un error de programación: que termine en 500.
    if type(error) not in _STATUS_BY_ERROR:
        raise error
    return JSONResponse({"detail": str(error)}, _STATUS_BY_ERROR[type(error)])


async def _handle_validation_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RequestValidationError)
    # No se devuelve el input: valores como NaN no se pueden serializar a JSON.
    detail = [
        {"loc": list(item["loc"]), "msg": item["msg"], "type": item["type"]}
        for item in error.errors()
    ]
    return JSONResponse({"detail": detail}, status.HTTP_422_UNPROCESSABLE_CONTENT)


# El handler de DomainError también atrapa sus subclases.
def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(DomainError, _handle_domain_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
