"""Value Objects inmutables (Money).

RESPONSABILIDAD (capa: domain)
Representar un monto con su moneda y garantizar que sea válido, incluidos sus
límites: como máximo AMOUNT_SCALE decimales y un valor menor que MAX_AMOUNT.

POO / SOLID
- Value Object: igualdad por valor (dos Money con igual monto y moneda son iguales)
  e inmutabilidad con @dataclass(frozen=True).
- Encapsulamiento: la validación (signo, tope, escala, moneda) vive en __post_init__ y la aritmética en add() y
  subtract().
- S: Money solo se ocupa de la aritmética y de las reglas de monto y moneda.

EN LA ENTREVISTA
"Make illegal states unrepresentable: la validación del constructor impide crear
un Money negativo, no finito o con un código mal formado, así que el resto del
código no vuelve a comprobarlo. Las operaciones devuelven un Money nuevo, lo que
evita efectos colaterales por referencias compartidas".
Precisión: del código de moneda se valida el formato (3 mayúsculas), no que exista
en la lista ISO 4217. La escala de 2 decimales es la misma para todas las monedas
(no contempla monedas sin decimales como JPY ni con 3 como KWD).
"Los límites del monto son regla de negocio, no de la base: por eso viven aquí y
la columna NUMERIC(18, 2) se deriva de estas constantes, no al revés".
"""

import re
from dataclasses import dataclass
from decimal import Decimal

from src.domain.exceptions import CurrencyMismatchError, InvalidAmountError

_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")

# Límites del dinero, en un único lugar. models.py (columna NUMERIC) y schemas.py
# (validación del body) los importan para no repetir los números.
AMOUNT_PRECISION = 18  # dígitos totales
AMOUNT_SCALE = 2  # decimales; la mínima unidad es 0.01
MAX_AMOUNT = Decimal(1).scaleb(AMOUNT_PRECISION - AMOUNT_SCALE)  # 10^16, excluido
_SMALLEST_UNIT = Decimal(1).scaleb(-AMOUNT_SCALE)


# frozen=True: reasignar un atributo lanza FrozenInstanceError (subclase de
# AttributeError). Además genera __eq__ y __hash__ basados en los valores.
@dataclass(frozen=True)
class Money:
    """Monto no negativo en una moneda con código estilo ISO 4217.

    Usa solo Decimal: en float, 0.1 + 0.2 != 0.3, y en dinero eso es un bug grave.
    """

    amount: Decimal
    currency: str

    # Se ejecuta justo después del __init__ generado por la dataclass. is_finite()
    # descarta NaN e Infinity, que son valores Decimal válidos pero no son dinero.
    def __post_init__(self) -> None:
        if not isinstance(self.amount, Decimal) or not self.amount.is_finite():
            raise InvalidAmountError("Amount must be a finite Decimal")
        if self.amount < 0:
            raise InvalidAmountError("Amount cannot be negative")
        # Tope antes que escala: con el valor acotado, quantize() no puede desbordar
        # la precisión del contexto Decimal. Rechazar (y no redondear) evita perder
        # centavos en silencio. Como add() construye un Money nuevo, un crédito que
        # superaría el tope falla ANTES de cambiar el saldo de la cuenta.
        if self.amount >= MAX_AMOUNT:
            raise InvalidAmountError("Amount exceeds the maximum supported value")
        if self.amount != self.amount.quantize(_SMALLEST_UNIT):
            raise InvalidAmountError(
                f"Amount cannot have more than {AMOUNT_SCALE} decimal places"
            )
        if not isinstance(self.currency, str) or not _CURRENCY_RE.match(self.currency):
            raise CurrencyMismatchError(f"Invalid currency code: {self.currency!r}")

    @classmethod
    def zero(cls, currency: str) -> "Money":
        return cls(Decimal("0"), currency)

    def is_zero(self) -> bool:
        return self.amount == 0

    # Un único lugar para la regla de moneda; add, subtract y >= la reutilizan.
    def _ensure_same_currency(self, other: "Money") -> None:
        if self.currency != other.currency:
            raise CurrencyMismatchError(
                f"Cannot operate on {self.currency} and {other.currency}"
            )

    def add(self, other: "Money") -> "Money":
        self._ensure_same_currency(other)
        # Devuelve una instancia nueva (no muta) y la vuelve a validar al construirla.
        return Money(self.amount + other.amount, self.currency)

    def subtract(self, other: "Money") -> "Money":
        """Devuelve self - other; lanza InvalidAmountError si el resultado es negativo."""
        self._ensure_same_currency(other)
        return Money(self.amount - other.amount, self.currency)

    # Sobrecarga de >=: permite escribir balance >= amount sin comparar por error
    # montos de monedas distintas.
    def __ge__(self, other: "Money") -> bool:
        self._ensure_same_currency(other)
        return self.amount >= other.amount
