"""Traducción de errores de dominio y de validación a respuestas HTTP.

RESPONSABILIDAD (capa: api)
Es la única tabla "excepción de dominio -> código HTTP":
404 PaymentNotFound | 409 IdempotencyConflict, RequestInProgress |
422 InvalidAmount, SameAccountTransfer, InvalidIdempotencyKey.

POO / SOLID
- S: centraliza el mapeo; las rutas no necesitan try/except para errores de negocio.
- O: para mapear un error nuevo se agrega una entrada a la tabla, sin cambiar el
  handler.

NOTAS
"409 es un conflicto con el estado actual del recurso; 422 es una entrada que no se
puede procesar. El dominio no conoce ninguno de los dos".
Detalle: la búsqueda recorre el MRO de la excepción, así que una subclase de un error
mapeado hereda el código de su ancestro más cercano. Un DomainError sin ningún
ancestro mapeado termina en 500 (es un error de programación). Por eso no están aquí
LedgerOperationError (la saga lo captura y lo convierte en estado del pago),
DuplicateIdempotencyKeyError (la ruta lo maneja reintentando) ni
InvalidPaymentStateError (un bug si llega a la api).
"""

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from src.domain.exceptions import (
    DomainError,
    IdempotencyConflictError,
    InvalidAmountError,
    InvalidIdempotencyKeyError,
    PaymentNotFoundError,
    RequestInProgressError,
    SameAccountTransferError,
)

_STATUS_BY_ERROR: dict[type[DomainError], int] = {
    PaymentNotFoundError: status.HTTP_404_NOT_FOUND,
    IdempotencyConflictError: status.HTTP_409_CONFLICT,
    # Mismo 409, otro mensaje: el cliente puede reintentar la misma request más tarde.
    RequestInProgressError: status.HTTP_409_CONFLICT,
    InvalidAmountError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    SameAccountTransferError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidIdempotencyKeyError: status.HTTP_422_UNPROCESSABLE_CONTENT,
}


# El MRO va de la clase más específica a la más general: gana el ancestro mapeado
# más cercano. issubclass() acota el tipo para el type checker (de type a
# type[DomainError]) y descarta object y Exception.
def _status_for(error: Exception) -> int | None:
    for error_type in type(error).__mro__:
        if issubclass(error_type, DomainError) and error_type in _STATUS_BY_ERROR:
            return _STATUS_BY_ERROR[error_type]
    return None


async def _handle_domain_error(_: Request, error: Exception) -> JSONResponse:
    status_code = _status_for(error)
    # Un DomainError sin mapear es un error de programación: que termine en 500.
    if status_code is None:
        raise error
    return JSONResponse({"detail": str(error)}, status_code)


async def _handle_validation_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RequestValidationError)
    # No se devuelve el input: valores como NaN no se pueden serializar a JSON.
    detail = [
        {"loc": list(item["loc"]), "msg": item["msg"], "type": item["type"]}
        for item in error.errors()
    ]
    return JSONResponse({"detail": detail}, status.HTTP_422_UNPROCESSABLE_CONTENT)


# Starlette elige el handler por la jerarquía: el de DomainError recibe también
# sus subclases, y _status_for decide el código.
def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(DomainError, _handle_domain_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
