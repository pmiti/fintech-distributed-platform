"""Registro de un movimiento aplicado (LedgerOperation) para deduplicar reintentos.

RESPONSABILIDAD (capa: domain)
Representar "con este reference_id ya se aplicó este movimiento sobre esta cuenta".
Es lo que permite a payments-service reintentar una llamada sin duplicar el
débito o el crédito, y es el historial contable: todo movimiento aprobado tiene una
LedgerOperation (reference_id obligatorio), así que el historial cuadra con el saldo.

POO / SOLID
- Value Object: @dataclass(frozen=True), igualdad por valor. matches() delega en
  esa igualdad: dos operaciones coinciden si tienen cuenta, tipo y monto iguales.
- S: solo describe el movimiento y sabe compararse; guardarlo es del repositorio.
- reference_id es un UUID obligatorio (no hay Optional): un movimiento sin identificar
  no puede existir como LedgerOperation.
- No usa Money a propósito: la moneda ya la fija la cuenta, y la tabla solo guarda
  el monto (NUMERIC). Es una limitación consciente, no un olvido.

EN LA ENTREVISTA
"Idempotencia = mismo reference_id, mismo efecto. Si el reintento trae otros datos
no es un reintento sino un error del cliente, por eso se responde 409 y no se
aplica nada".
"""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from uuid import UUID


# StrEnum: el valor ("DEBIT"/"CREDIT") es el mismo texto que se guarda en la base.
class OperationType(StrEnum):
    DEBIT = "DEBIT"
    CREDIT = "CREDIT"


@dataclass(frozen=True)
class LedgerOperation:
    reference_id: UUID
    account_id: str
    operation_type: OperationType
    amount: Decimal

    def matches(self, other: "LedgerOperation") -> bool:
        # reference_id no se compara: es la clave por la que se buscó.
        return (
            self.account_id == other.account_id
            and self.operation_type == other.operation_type
            and self.amount == other.amount
        )
