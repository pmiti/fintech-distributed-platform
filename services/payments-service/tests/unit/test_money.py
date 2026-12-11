"""Tests unitarios del value object Money.

RESPONSABILIDAD (tests unitarios de dominio)
Cubren: monto válido, igualdad por valor, inmutabilidad, rechazo de cero, negativos,
float, NaN/Infinity, más de 2 decimales, tope 10^16 y monedas mal formadas.

POO / SOLID
No aplica: son pruebas de una clase sin dependencias.

EN LA ENTREVISTA
"Cada regla del constructor tiene su test, incluido el borde exacto del tope
(10^16 - 0.01 entra, 10^16 no)".

CÓMO CORRERLOS (desde services/payments-service)
    make test-unit
"""

from decimal import Decimal

import pytest

from src.domain.exceptions import InvalidAmountError
from src.domain.value_objects import MAX_AMOUNT, Money


def test_valid_money_keeps_amount_and_currency() -> None:
    money = Money(Decimal("10.50"), "USD")
    assert money.amount == Decimal("10.50")
    assert money.currency == "USD"


def test_money_equality_is_by_value() -> None:
    assert Money(Decimal("1.00"), "USD") == Money(Decimal("1.0"), "USD")
    assert Money(Decimal("1"), "USD") != Money(Decimal("1"), "EUR")


def test_money_is_immutable() -> None:
    money = Money(Decimal("1"), "USD")
    with pytest.raises(AttributeError):
        money.amount = Decimal("2")  # type: ignore[misc]


# Un pago de cero o negativo no tiene sentido de negocio.
@pytest.mark.parametrize("value", ["0", "0.00", "-1", "-0.01"])
def test_money_rejects_zero_and_negative(value: str) -> None:
    with pytest.raises(InvalidAmountError):
        Money(Decimal(value), "USD")


def test_money_rejects_float() -> None:
    with pytest.raises(InvalidAmountError):
        Money(1.5, "USD")  # type: ignore[arg-type]


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity"])
def test_money_rejects_non_finite(value: str) -> None:
    with pytest.raises(InvalidAmountError):
        Money(Decimal(value), "USD")


@pytest.mark.parametrize("value", ["0.001", "1.005", "10.999"])
def test_money_rejects_more_than_two_decimals(value: str) -> None:
    with pytest.raises(InvalidAmountError):
        Money(Decimal(value), "USD")


def test_money_accepts_largest_supported_amount() -> None:
    largest = MAX_AMOUNT - Decimal("0.01")
    assert Money(largest, "USD").amount == largest


def test_money_rejects_amount_at_or_above_maximum() -> None:
    with pytest.raises(InvalidAmountError):
        Money(MAX_AMOUNT, "USD")


@pytest.mark.parametrize("code", ["usd", "US", "USDD", "", "12$"])
def test_money_rejects_invalid_currency(code: str) -> None:
    with pytest.raises(InvalidAmountError):
        Money(Decimal("1"), code)
