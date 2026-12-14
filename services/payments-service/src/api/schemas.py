"""Esquemas de request y response (solo capa de transporte).

RESPONSABILIDAD (capa: api)
Validar la forma de la entrada y definir el JSON de salida de los pagos.

POO / SOLID
- Herencia: todos extienden pydantic.BaseModel.
- S: validan formato; el signo, el cero, el tope y que origen y destino sean
  distintos son reglas del dominio (Money, Payment).
- I: cada operación tiene un esquema con solo los campos que necesita.

EN LA ENTREVISTA
"El dinero viaja como string ('10.50'). Un número JSON con decimales se parsea como
float y puede perder precisión, así que se rechaza. La Idempotency-Key NO va en el
body sino en un header: es metadato del request, no parte del recurso".
Ojo: en las clases Pydantic se comenta con # porque su docstring se publica en
OpenAPI (/docs).
"""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.domain.entities import Payment
from src.domain.value_objects import AMOUNT_PRECISION, AMOUNT_SCALE

# Tipo reutilizable: la regla de formato de moneda se declara una sola vez.
CurrencyCode = Annotated[str, Field(pattern=r"^[A-Z]{3}$", examples=["USD"])]


# extra="forbid": un campo desconocido produce 422 en vez de ignorarse en silencio.
class CreatePaymentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_account_id: UUID
    destination_account_id: UUID
    # Mismos límites que Money (de ahí salen las constantes): un monto mal formado se
    # rechaza antes de llegar al dominio y queda documentado en OpenAPI.
    amount: Annotated[
        Decimal,
        Field(
            max_digits=AMOUNT_PRECISION,
            decimal_places=AMOUNT_SCALE,
            examples=["10.50"],
        ),
    ]
    currency: CurrencyCode = "USD"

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
class PaymentResponse(BaseModel):
    id: UUID
    idempotency_key: str
    source_account_id: UUID
    destination_account_id: UUID
    amount: str  # string, para que el cliente no lea el dinero como float
    currency: str
    status: str
    failure_reason: str | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_entity(cls, payment: Payment) -> "PaymentResponse":
        return cls(
            id=payment.id,
            idempotency_key=payment.idempotency_key,
            source_account_id=payment.source_account_id,
            destination_account_id=payment.destination_account_id,
            amount=f"{payment.amount.amount:.2f}",
            currency=payment.amount.currency,
            status=payment.status.value,
            failure_reason=payment.failure_reason,
            created_at=payment.created_at,
            updated_at=payment.updated_at,
        )


class HealthResponse(BaseModel):
    status: Literal["ok", "unavailable"]
    database: Literal["up", "down"]
