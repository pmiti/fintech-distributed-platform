"""Excepciones de negocio lanzadas por el servicio de pagos.

RESPONSABILIDAD (capa: domain)
Expresar los fallos en lenguaje de negocio. La futura capa api los traducirá a HTTP
sin que el dominio sepa que HTTP existe.

POO / SOLID
- Herencia: DomainError es la base de todos los demás; permite capturar "cualquier
  error de negocio" (except DomainError) o uno concreto.
- S: este módulo solo define errores.
- O: un error nuevo se agrega sin modificar los existentes.

NOTAS
"Uso una jerarquía propia en vez de ValueError o de HTTPException: la primera no
distingue un error de negocio de un bug, y la segunda acoplaría el dominio al
framework web".
Nota: LedgerOperationError representa que el ledger rechazó o no pudo ejecutar una
operación; es el único error que la saga captura para decidir (FAILED o compensar).
DuplicateIdempotencyKeyError la lanza el repositorio cuando la base rechaza la clave
repetida (UNIQUE); no tiene código HTTP propio porque la capa api la maneja
reintentando el request (ver routes.py).
RequestInProgressError la lanza el caso de uso cuando otro request con la misma clave
todavía se está procesando (lock de request en curso); la capa api la traduce a 409.
InvalidIdempotencyKeyError no estaba en la lista original: se agregó porque una
clave vacía no es ni un monto inválido ni un conflicto de idempotencia.
"""


class DomainError(Exception):
    """Clase base de toda violación de una regla de negocio."""


class InvalidAmountError(DomainError):
    """El monto o la moneda no son válidos para un pago."""


class InvalidIdempotencyKeyError(DomainError):
    """La clave de idempotencia está vacía o solo tiene espacios."""


class SameAccountTransferError(DomainError):
    """La cuenta de origen y la de destino son la misma."""


class InvalidPaymentStateError(DomainError):
    """Se intentó una transición de estado que el pago no admite."""


class PaymentNotFoundError(DomainError):
    """No existe un pago con ese identificador."""


class IdempotencyConflictError(DomainError):
    """La clave de idempotencia ya se usó con parámetros distintos."""


class RequestInProgressError(DomainError):
    """Otro request con la misma clave de idempotencia todavía se está procesando."""


class DuplicateIdempotencyKeyError(DomainError):
    """Otro pago ya guardó esa clave de idempotencia (carrera entre dos requests)."""


class LedgerOperationError(DomainError):
    """El ledger no pudo ejecutar un débito o un crédito."""
