"""Casos de uso de pagos (CreatePaymentUseCase y GetPaymentUseCase) y su agrupación.

RESPONSABILIDAD (capa: application)
Crear un pago de forma idempotente y orquestar la saga contra el ledger (débito,
crédito y compensación); consultar un pago. No conoce HTTP ni SQL.

POO / SOLID
- D (inyección de dependencias): reciben PaymentRepository y LedgerGateway por el
  constructor y no importan nada de infrastructure.
- S: un caso de uso por clase y por operación; las reglas de transición viven en
  Payment y las de monto en Money, aquí solo se decide el orden de los pasos.
- Composición: el caso de uso "tiene" un repositorio y un gateway, no hereda.
- Value Object de salida: CreatePaymentResult (frozen) dice si el pago se creó o es
  una repetición idempotente, para que la capa api elija 201 o 200 sin adivinar.

SAGA (orquestada, sin transacción distribuida)
  1. Guarda el pago PENDING.
  2. debit(origen). Si falla -> FAILED (no se movió dinero).
  3. credit(destino). Si va bien -> COMPLETED.
  4. Si credit falla -> compensación: credit(origen) devuelve el débito.
     Si compensa -> COMPENSATED; si la compensación también falla ->
     COMPENSATION_FAILED (dinero retenido: requiere intervención manual).
Decisión de diseño: un fallo del ledger NO se propaga como excepción. El pago es un
resultado persistido y consultable; se devuelve el Payment con su estado final
(FAILED, COMPENSATED...) y el llamador decide cómo responder. Solo se propagan los
errores de validación de entrada (monto, misma cuenta, conflicto de idempotencia).

REFERENCE_ID POR PASO
El ledger deduplica por reference_id (UNIQUE) y rechaza con 409 reutilizarlo con otra
cuenta, tipo o monto. Por eso cada paso usa uuid5(payment.id, "debit" | "credit" |
"compensate"): distintos entre sí (el débito y la compensación, que es un crédito a
la cuenta de origen, nunca colisionan) pero determinísticos (reintentar el mismo paso
envía el mismo id y el ledger no repite el movimiento).

IDEMPOTENCIA
Si la clave ya existe con los mismos origen, destino y monto, se devuelve el pago
existente sin volver a llamar al ledger, sea cual sea su estado (incluido FAILED: no
se reintenta sola; hay que usar otra clave). Con parámetros distintos se lanza
IdempotencyConflictError. El Payment se construye ANTES de buscar la clave para que
una entrada inválida se rechace siempre, exista o no la clave.

EN LA ENTREVISTA
"Primero persisto el intento en PENDING y después toco el ledger: si el proceso cae a
mitad de la saga queda un rastro del dinero en vuelo. Lo testeo con fakes
configurables, sin mocks atados a qué métodos se llaman".
Límites actuales:
- La carrera de dos requests con la misma clave la resuelve el UNIQUE de la base: el
  repositorio lanza DuplicateIdempotencyKeyError y la capa api reintenta (el caso de
  uso no maneja la transacción, así que no puede reintentar él).
- El caso de uso no sabe de transacciones: cada save() del repositorio confirma por su
  cuenta. El PENDING queda durable ANTES del débito, así que si el proceso cae a mitad
  de la saga el rastro sobrevive. Pero nadie lo reanuda todavía (falta el caso de uso
  de recuperación) y, entre el débito y el save final, el pago figura PENDING aunque el
  dinero ya se movió. No hay outbox.
- Solo se captura LedgerOperationError; cualquier otra excepción (p. ej. un fallo de
  save() tras el débito) se propaga.
"""

from dataclasses import dataclass
from uuid import UUID, uuid4, uuid5

from src.domain.entities import Payment
from src.domain.exceptions import (
    IdempotencyConflictError,
    LedgerOperationError,
    PaymentNotFoundError,
)
from src.domain.repositories import LedgerGateway, PaymentRepository
from src.domain.value_objects import Money


# frozen=True: es un resultado, no cambia después de construirse.
@dataclass(frozen=True)
class CreatePaymentResult:
    payment: Payment
    created: bool  # False: reintento idempotente que devolvió un pago existente


# uuid5 es determinístico: el mismo (payment_id, paso) siempre da el mismo UUID.
def _step_reference(payment_id: UUID, step: str) -> UUID:
    return uuid5(payment_id, step)


class CreatePaymentUseCase:
    """Crea un pago idempotente y ejecuta la saga; devuelve el pago ya en estado final."""

    def __init__(self, payments: PaymentRepository, ledger: LedgerGateway) -> None:
        self._payments = payments
        self._ledger = ledger

    async def execute(
        self,
        idempotency_key: str,
        source_account_id: UUID,
        destination_account_id: UUID,
        amount: Money,
    ) -> CreatePaymentResult:
        # El ID (UUID v4) se genera en la aplicación: se conoce antes de guardar.
        payment = Payment(
            payment_id=uuid4(),
            idempotency_key=idempotency_key,
            source_account_id=source_account_id,
            destination_account_id=destination_account_id,
            amount=amount,
        )

        existing = await self._payments.get_by_idempotency_key(idempotency_key)
        if existing is not None:
            return CreatePaymentResult(self._replay(existing, payment), created=False)

        await self._payments.save(payment)

        try:
            await self._ledger.debit(
                source_account_id, amount, _step_reference(payment.id, "debit")
            )
        except LedgerOperationError as error:
            payment.mark_failed(str(error))
            await self._payments.save(payment)
            return CreatePaymentResult(payment, created=True)

        try:
            await self._ledger.credit(
                destination_account_id, amount, _step_reference(payment.id, "credit")
            )
        except LedgerOperationError as credit_error:
            return CreatePaymentResult(await self._compensate(payment, credit_error), created=True)

        payment.mark_completed()
        await self._payments.save(payment)
        return CreatePaymentResult(payment, created=True)

    # Compara los datos de negocio, no el id ni las fechas: el reintento trae un id
    # nuevo (descartado) y debe considerarse "el mismo pedido".
    @staticmethod
    def _replay(existing: Payment, candidate: Payment) -> Payment:
        if (
            existing.source_account_id != candidate.source_account_id
            or existing.destination_account_id != candidate.destination_account_id
            or existing.amount != candidate.amount
        ):
            raise IdempotencyConflictError(
                f"Idempotency key {existing.idempotency_key!r} was already used "
                "with different parameters"
            )
        return existing

    # Devuelve el dinero a la cuenta de origen. El motivo guardado siempre incluye
    # el error del crédito; si la compensación también falla, se agregan ambos.
    async def _compensate(self, payment: Payment, credit_error: LedgerOperationError) -> Payment:
        reason = f"Credit failed: {credit_error}"
        try:
            await self._ledger.credit(
                payment.source_account_id,
                payment.amount,
                _step_reference(payment.id, "compensate"),
            )
        except LedgerOperationError as compensation_error:
            payment.mark_compensation_failed(f"{reason}; compensation failed: {compensation_error}")
        else:
            payment.mark_compensated(reason)
        await self._payments.save(payment)
        return payment


class GetPaymentUseCase:
    """Consulta un pago por id; nunca devuelve None."""

    def __init__(self, payments: PaymentRepository) -> None:
        self._payments = payments

    # Se lanza un error de negocio en vez de propagar None y obligar a cada
    # consumidor a comprobarlo.
    async def execute(self, payment_id: UUID) -> Payment:
        payment = await self._payments.get_by_id(payment_id)
        if payment is None:
            raise PaymentNotFoundError(f"Payment {payment_id} not found")
        return payment


# Los dos casos de uso comparten un repositorio, y por tanto una transacción: se
# agrupan para que el composition root arme una unidad de trabajo por request.
@dataclass(frozen=True)
class PaymentUseCases:
    create: CreatePaymentUseCase
    get: GetPaymentUseCase
