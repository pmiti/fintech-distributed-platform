"""Value Objects inmutables (Money).

RESPONSABILIDAD (capa: domain)
Representar el monto de un pago con su moneda y garantizar que sea válido: mayor que
cero, con como máximo AMOUNT_SCALE decimales y menor que MAX_AMOUNT.

POO / SOLID
- Value Object: igualdad por valor (dos Money con igual monto y moneda son iguales)
  e inmutabilidad con @dataclass(frozen=True).
- Encapsulamiento: toda la validación (finito, positivo, tope, escala, moneda) vive
  en __post_init__; el resto del código no vuelve a comprobarla.
- S: Money solo se ocupa de las reglas de monto y moneda.

EN LA ENTREVISTA
"Make illegal states unrepresentable: no se puede construir un Money cero,
negativo, no finito, con más de 2 decimales o con un código de moneda mal formado".
Diferencias con el Money de ledger-service (copia deliberada, no librería compartida
todavía): aquí el monto debe ser > 0 (un pago de cero no tiene sentido) y no hay
aritmética (add/subtract/>=) porque este servicio nunca calcula saldos. Un código de
moneda inválido lanza InvalidAmountError, porque la jerarquía de este servicio no
tiene un error de moneda propio.
Precisión: del código de moneda se valida el formato (3 mayúsculas), no que exista
en ISO 4217. La escala de 2 decimales es la misma para todas las monedas.
"""

import re
from dataclasses import dataclass
from decimal import Decimal

from src.domain.exceptions import InvalidAmountError

_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")

# Mismos límites que NUMERIC(18, 2) del ledger: un pago que el ledger no puede
# registrar se rechaza aquí, antes de iniciar la saga.
AMOUNT_PRECISION = 18  # dígitos totales
AMOUNT_SCALE = 2  # decimales; la mínima unidad es 0.01
MAX_AMOUNT = Decimal(1).scaleb(AMOUNT_PRECISION - AMOUNT_SCALE)  # 10^16, excluido
_SMALLEST_UNIT = Decimal(1).scaleb(-AMOUNT_SCALE)


# frozen=True: reasignar un atributo lanza FrozenInstanceError. Además genera __eq__
# y __hash__ basados en los valores.
@dataclass(frozen=True)
class Money:
    """Monto positivo en una moneda con código estilo ISO 4217.

    Usa solo Decimal: en float, 0.1 + 0.2 != 0.3, y en dinero eso es un bug grave.
    """

    amount: Decimal
    currency: str

    # Se ejecuta justo después del __init__ generado por la dataclass. is_finite()
    # descarta NaN e Infinity, que son valores Decimal válidos pero no son dinero.
    def __post_init__(self) -> None:
        if not isinstance(self.amount, Decimal) or not self.amount.is_finite():
            raise InvalidAmountError("Amount must be a finite Decimal")
        if self.amount <= 0:
            raise InvalidAmountError("Amount must be greater than zero")
        # Tope antes que escala: con el valor acotado, quantize() no puede desbordar
        # la precisión del contexto Decimal. Se rechaza (no se redondea) para no
        # perder centavos en silencio.
        if self.amount >= MAX_AMOUNT:
            raise InvalidAmountError("Amount exceeds the maximum supported value")
        if self.amount != self.amount.quantize(_SMALLEST_UNIT):
            raise InvalidAmountError(
                f"Amount cannot have more than {AMOUNT_SCALE} decimal places"
            )
        if not isinstance(self.currency, str) or not _CURRENCY_RE.match(self.currency):
            raise InvalidAmountError(f"Invalid currency code: {self.currency!r}")
