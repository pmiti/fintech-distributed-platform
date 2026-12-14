"""Esquemas de request y response (solo capa de transporte).

RESPONSABILIDAD (capa: api)
Validar la forma de la entrada y definir el JSON de salida.

POO / SOLID
- Herencia: todos extienden pydantic.BaseModel.
- S: validan formato; el signo, el cero y la coincidencia de moneda son del
  dominio.
- I: cada operación tiene un esquema con solo los campos que necesita.

EN LA ENTREVISTA
"El dinero viaja como string ('10.50'). Un número JSON con decimales se parsea
como float y puede perder precisión, así que se rechaza".
Ojo: en las clases Pydantic se comenta con # porque su docstring se publica en
OpenAPI (/docs). El docstring en inglés de AmountOperationRequest es parte de la
API.
"""

from decimal import Decimal
from typing import Annotated, Literal

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.domain.entities import Account
from src.domain.value_objects import AMOUNT_PRECISION, AMOUNT_SCALE

# Tipo reutilizable: la regla de formato de moneda se declara una sola vez.
CurrencyCode = Annotated[str, Field(pattern=r"^[A-Z]{3}$", examples=["USD"])]


# extra="forbid": un campo desconocido (p. ej. "balance") produce 422 en vez de
# ignorarse en silencio.
class CreateAccountRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    currency: CurrencyCode


class AmountOperationRequest(BaseModel):
    """Body for credit and debit. reference_id (UUID) is required and makes the call
    idempotent: repeating it with the same data returns the account unchanged, and
    reusing it with different data returns 409. Sign and zero checks belong to the
    domain."""

    model_config = ConfigDict(extra="forbid")

    # Mismos límites que Money (de ahí salen las constantes): un monto mal formado
    # se rechaza antes de llegar al dominio y queda documentado en OpenAPI. El tope
    # del SALDO resultante lo sigue controlando Money.
    amount: Annotated[
        Decimal,
        Field(
            max_digits=AMOUNT_PRECISION,
            decimal_places=AMOUNT_SCALE,
            examples=["10.50"],
        ),
    ]
    currency: CurrencyCode
    # Obligatorio: identifica el movimiento. Reintentar la misma llamada con el mismo
    # reference_id no repite el movimiento (200), y reutilizarlo con otros datos es 409.
    # Si falta en el JSON, Pydantic responde 422. Cada movimiento nuevo lleva el suyo.
    reference_id: UUID

    # mode="before": se ejecuta sobre el valor crudo, antes de convertirlo a Decimal.
    @field_validator("amount", mode="before")
    @classmethod
    def reject_json_floats(cls, value: object) -> object:
        # Un número JSON con decimales ya llega aquí convertido en float.
        if isinstance(value, float):
            raise ValueError('Send decimal amounts as strings, e.g. "10.50"')
        return value


# DTO de salida: la entidad no se serializa directamente, así el contrato HTTP y el
# dominio evolucionan por separado.
class AccountResponse(BaseModel):
    id: str
    currency: str
    balance: str  # string, para que el cliente no lea el dinero como float
    is_active: bool

    @classmethod
    def from_entity(cls, account: Account) -> "AccountResponse":
        return cls(
            id=account.id,
            currency=account.currency,
            balance=f"{account.balance.amount:.2f}",
            is_active=account.is_active,
        )


class HealthResponse(BaseModel):
    status: Literal["ok", "unavailable"]
    database: Literal["up", "down"]
