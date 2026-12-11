"""Entidad Payment: un pago entre dos cuentas del ledger y su ciclo de vida.

RESPONSABILIDAD (capa: domain)
Un pago y sus invariantes: origen distinto de destino, clave de idempotencia no
vacía y transiciones de estado válidas. Solo conoce su propio estado; no sabe cómo
se mueve el dinero (eso lo orquesta la capa application).

POO / SOLID
- Encapsulamiento: los atributos son privados y se exponen con properties de solo
  lectura; el estado solo cambia con mark_completed(), mark_failed(), etc. El guion
  bajo es una convención: Python no impide el acceso privado.
- Entidad vs. Value Object: Payment tiene identidad (id) y cambia con el tiempo;
  Money se define solo por su valor. Por eso Payment NO es un dataclass frozen.
- Máquina de estados mínima: PENDING es el único estado desde el que se puede salir;
  COMPLETED, FAILED, COMPENSATED y COMPENSATION_FAILED son terminales.
- S: reglas de un pago; nada de persistencia, HTTP ni llamadas al ledger.

EN LA ENTREVISTA
"Tell, don't ask: el caso de uso no escribe payment.status = ...; le pide al pago que
se marque como fallido y el pago decide si esa transición es legal. Así no hay un
modelo anémico y no se puede pasar de COMPLETED a FAILED por error".
Límites actuales: no se valida que el motivo (reason) sea no vacío, y COMPENSATED /
COMPENSATION_FAILED también salen solo de PENDING porque la saga no cambia el estado
entre el débito y la compensación.
"""

from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID

from src.domain.exceptions import (
    InvalidIdempotencyKeyError,
    InvalidPaymentStateError,
    SameAccountTransferError,
)
from src.domain.value_objects import Money


# StrEnum: valores legibles en logs y JSON ("PENDING") y comparables con str.
class PaymentStatus(StrEnum):
    PENDING = "PENDING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    COMPENSATED = "COMPENSATED"
    COMPENSATION_FAILED = "COMPENSATION_FAILED"


class Payment:
    """Agregado Payment: nace PENDING y pasa a un estado terminal una sola vez."""

    # Un pago nuevo siempre nace PENDING y sin motivo de fallo: el constructor no
    # acepta status. Las reglas se validan aquí, así no existe un Payment inválido.
    def __init__(
        self,
        payment_id: UUID,
        idempotency_key: str,
        source_account_id: UUID,
        destination_account_id: UUID,
        amount: Money,
    ) -> None:
        if not idempotency_key.strip():
            raise InvalidIdempotencyKeyError("Idempotency key cannot be empty")
        if source_account_id == destination_account_id:
            raise SameAccountTransferError(
                "Source and destination accounts must be different"
            )
        self._id = payment_id
        self._idempotency_key = idempotency_key
        self._source_account_id = source_account_id
        self._destination_account_id = destination_account_id
        self._amount = amount
        self._status = PaymentStatus.PENDING
        self._failure_reason: str | None = None
        # datetime aware en UTC: un datetime "naive" es ambiguo entre servidores.
        now = datetime.now(UTC)
        self._created_at = now
        self._updated_at = now

    @classmethod
    def restore(
        cls,
        payment_id: UUID,
        idempotency_key: str,
        source_account_id: UUID,
        destination_account_id: UUID,
        amount: Money,
        status: PaymentStatus,
        failure_reason: str | None,
        created_at: datetime,
        updated_at: datetime,
    ) -> "Payment":
        """Reconstruye un pago ya persistido. Es solo para repositorios.

        Reutiliza el constructor (así se vuelven a validar las invariantes) y luego
        asigna el estado guardado sin pasar por las transiciones: un pago
        COMPLETED se carga como COMPLETED, no se "completa" otra vez.
        """
        payment = cls(
            payment_id=payment_id,
            idempotency_key=idempotency_key,
            source_account_id=source_account_id,
            destination_account_id=destination_account_id,
            amount=amount,
        )
        payment._status = status
        payment._failure_reason = failure_reason
        payment._created_at = created_at
        payment._updated_at = updated_at
        return payment

    @property
    def id(self) -> UUID:
        return self._id

    @property
    def idempotency_key(self) -> str:
        return self._idempotency_key

    @property
    def source_account_id(self) -> UUID:
        return self._source_account_id

    @property
    def destination_account_id(self) -> UUID:
        return self._destination_account_id

    @property
    def amount(self) -> Money:
        return self._amount

    @property
    def status(self) -> PaymentStatus:
        return self._status

    @property
    def failure_reason(self) -> str | None:
        return self._failure_reason

    @property
    def created_at(self) -> datetime:
        return self._created_at

    @property
    def updated_at(self) -> datetime:
        return self._updated_at

    # Único punto donde cambia el estado: valida la transición y registra la hora.
    # Si lanza, el pago queda exactamente como estaba.
    def _transition(self, new_status: PaymentStatus, reason: str | None) -> None:
        if self._status is not PaymentStatus.PENDING:
            raise InvalidPaymentStateError(
                f"Payment {self._id} is {self._status} and cannot become {new_status}"
            )
        self._status = new_status
        self._failure_reason = reason
        self._updated_at = datetime.now(UTC)

    def mark_completed(self) -> None:
        self._transition(PaymentStatus.COMPLETED, None)

    def mark_failed(self, reason: str) -> None:
        self._transition(PaymentStatus.FAILED, reason)

    def mark_compensated(self, reason: str) -> None:
        self._transition(PaymentStatus.COMPENSATED, reason)

    def mark_compensation_failed(self, reason: str) -> None:
        self._transition(PaymentStatus.COMPENSATION_FAILED, reason)
