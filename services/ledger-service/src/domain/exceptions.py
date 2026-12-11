"""Excepciones de negocio lanzadas por el sistema.

RESPONSABILIDAD (capa: domain)
Expresar los fallos en lenguaje de negocio. La capa api los traduce a HTTP
(404/409/422) sin que el dominio sepa que HTTP existe.

POO / SOLID
- Herencia: DomainError es la base de InvalidAmountError, InsufficientFundsError,
  etc. Permite capturar "cualquier error de negocio" (except DomainError) o uno
  concreto.
- S: este módulo solo define errores.
- O: se agrega un error nuevo sin modificar las clases existentes. Matiz: para que
  tenga un código HTTP propio hay que sumarlo a la tabla de api/errors.py; si no,
  responde 500.

EN LA ENTREVISTA
"Uso una jerarquía propia en vez de ValueError o de HTTPException: la primera no
distingue un error de negocio de un bug, y la segunda acoplaría el dominio al
framework web".
"""


class DomainError(Exception):
    """Clase base de toda violación de una regla de negocio."""


class InvalidAmountError(DomainError):
    """El monto no es un Decimal válido, es negativo, es cero donde no se permite,
    tiene más decimales de los admitidos o supera el tope.
    """


class CurrencyMismatchError(DomainError):
    """La moneda es inválida o la operación mezcla dos monedas distintas."""


class InsufficientFundsError(DomainError):
    """El débito dejaría la cuenta con saldo negativo."""


class InactiveAccountError(DomainError):
    """Se intentó operar sobre una cuenta desactivada."""


class IdempotencyConflictError(DomainError):
    """Se reutilizó un reference_id con otra cuenta, otro tipo de operación u otro
    monto que los de la operación ya registrada.
    """


class AccountNotFoundError(DomainError):
    """No existe una cuenta con ese identificador.

    Existe para que el caso de uso nunca devuelva None a sus consumidores.
    """
