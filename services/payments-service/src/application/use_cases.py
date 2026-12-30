"""Casos de uso de pagos (crear, consultar, recuperar PENDING) y la saga que comparten.

RESPONSABILIDAD (capa: application)
Crear un pago de forma idempotente y orquestar la saga contra el ledger (débito,
crédito y compensación); consultar un pago; reanudar los pagos PENDING huérfanos.
No conoce HTTP ni SQL.

POO / SOLID
- D (inyección de dependencias): reciben PaymentRepository, LedgerGateway y
  PaymentEventPublisher por el constructor y no importan nada de infrastructure.
- S: un caso de uso por clase y por operación; las reglas de transición viven en
  Payment y las de monto en Money, aquí solo se decide el orden de los pasos. La
  saga vive en PaymentSaga (una sola razón de cambio) y la usan CreatePaymentUseCase
  y RecoverPendingPaymentsUseCase: la lógica de los pasos no se duplica.
- D: el lock también se inyecta como protocolo (IdempotencyLock): en producción es
  Redis, en los tests un fake en memoria.
- I: la recuperación depende de PendingPaymentFinder (un método) y no de todo
  PaymentRepository: solo pide listar los PENDING viejos y releer un pago.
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

EVENTOS
Después de guardar el estado final, PaymentSaga publica un PaymentEvent, tanto al crear
como al recuperar. Nunca antes del save(), para no anunciar algo que no quedó guardado.
Si publicar falla, se registra en el log y el pago se devuelve igual: el dinero ya se
movió y el estado ya está confirmado. Ese evento se pierde (también si el proceso cae
entre el commit y la publicación); un reintento idempotente no lo vuelve a publicar.

REFERENCE_ID POR PASO
El ledger deduplica por reference_id (UNIQUE) y rechaza con 409 reutilizarlo con otra
cuenta, tipo o monto. Por eso cada paso usa uuid5(payment.id, "debit" | "credit" |
"compensate"): distintos entre sí (el débito y la compensación, que es un crédito a
la cuenta de origen, nunca colisionan) pero determinísticos (reintentar el mismo paso
envía el mismo id y el ledger no repite el movimiento).

RECUPERACIÓN
Si el proceso cae a mitad de la saga queda un PENDING. RecoverPendingPaymentsUseCase
toma los PENDING creados hace más que un umbral y vuelve a correr la saga completa:
como los reference_id son determinísticos, el ledger reconoce los pasos ya hechos y
no repite el movimiento. El umbral evita tocar pagos que otro request todavía está
procesando.
Antes de reanudar cada pago toma el IdempotencyLock con su clave (el mismo que usa la
creación): si otro request o corrida lo tiene, lo saltea (skipped). Con el lock tomado
relee el pago, porque la lista puede estar desactualizada: si ya no está PENDING,
también lo saltea. Así dos corridas solapadas no reanudan el mismo pago.

LOCK DE REQUEST EN CURSO
Antes de buscar la clave, el caso de uso toma un IdempotencyLock por clave. Si otro
request con la misma clave todavía lo tiene, lanza RequestInProgressError (la api
responde 409) sin tocar la base ni el ledger; el lock se libera siempre al terminar,
con éxito o con error. Es una mejora de la respuesta: la garantía de unicidad sigue
siendo el UNIQUE de PostgreSQL y, si el lock falla o vence, todo funciona como antes.

IDEMPOTENCIA
Si la clave ya existe con los mismos origen, destino y monto, se devuelve el pago
existente sin volver a llamar al ledger, sea cual sea su estado (incluido FAILED: no
se reintenta sola; hay que usar otra clave). Con parámetros distintos se lanza
IdempotencyConflictError. El Payment se construye ANTES de buscar la clave para que
una entrada inválida se rechace siempre, exista o no la clave.

NOTAS
"Primero persisto el intento en PENDING y después toco el ledger: si el proceso cae a
mitad de la saga queda un rastro del dinero en vuelo. Lo testeo con fakes
configurables, sin mocks atados a qué métodos se llaman".
Límites actuales:
- La carrera de dos requests con la misma clave la resuelve el UNIQUE de la base: el
  repositorio lanza DuplicateIdempotencyKeyError y la capa api reintenta (el caso de
  uso no maneja la transacción, así que no puede reintentar él).
- El caso de uso no sabe de transacciones: cada save() del repositorio confirma por su
  cuenta. El PENDING queda durable ANTES del débito, así que si el proceso cae a mitad
  de la saga el rastro sobrevive y RecoverPendingPaymentsUseCase lo reanuda (por comando
  o con Celery Beat). Entre el débito y el save final, el pago figura PENDING aunque el
  dinero ya se movió. No hay outbox: un evento que no se pudo publicar no se reenvía.
- La recuperación asume que el ledger deduplica por reference_id (reintentar un paso ya
  hecho no falla). El lock por pago es best-effort: sin Redis, o si vence antes de que
  termine la saga, dos procesos pueden reanudar el mismo pago; el dinero no se duplica
  (idempotencia del ledger) pero ambos intentan guardar el estado final.
- Solo se captura LedgerOperationError; cualquier otra excepción (p. ej. un fallo de
  save() tras el débito) se propaga.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import UUID, uuid4, uuid5

from src.domain.entities import Payment, PaymentStatus
from src.domain.events import PaymentEvent
from src.domain.exceptions import (
    IdempotencyConflictError,
    LedgerOperationError,
    PaymentNotFoundError,
    RequestInProgressError,
)
from src.domain.repositories import (
    IdempotencyLock,
    LedgerGateway,
    PaymentEventPublisher,
    PaymentRepository,
)
from src.domain.value_objects import Money

logger = logging.getLogger(__name__)


# frozen=True: es un resultado, no cambia después de construirse.
@dataclass(frozen=True)
class CreatePaymentResult:
    payment: Payment
    created: bool  # False: reintento idempotente que devolvió un pago existente


# uuid5 es determinístico: el mismo (payment_id, paso) siempre da el mismo UUID.
def _step_reference(payment_id: UUID, step: str) -> UUID:
    return uuid5(payment_id, step)


class PaymentSaga:
    """Corre la saga sobre un pago PENDING, guarda su estado final y publica el evento."""

    def __init__(
        self,
        payments: PaymentRepository,
        ledger: LedgerGateway,
        publisher: PaymentEventPublisher,
    ) -> None:
        self._payments = payments
        self._ledger = ledger
        self._publisher = publisher

    # Sirve para un pago recién creado y para reanudar uno huérfano: los reference_id
    # son los mismos, así que repetir un paso ya hecho no mueve el dinero otra vez.
    async def run(self, payment: Payment) -> Payment:
        await self._execute(payment)
        # Un solo punto de publicación para los cuatro finales, ya confirmados.
        await self._publish(payment)
        return payment

    # Publicar es secundario: un fallo del broker no debe convertir en error un pago cuyo
    # dinero ya se movió. Por eso se captura todo y solo se registra.
    async def _publish(self, payment: Payment) -> None:
        try:
            await self._publisher.publish(PaymentEvent.from_payment(payment))
        except Exception:
            logger.exception("Could not publish event for payment %s", payment.id)

    async def _execute(self, payment: Payment) -> None:
        try:
            await self._ledger.debit(
                payment.source_account_id, payment.amount, _step_reference(payment.id, "debit")
            )
        except LedgerOperationError as error:
            payment.mark_failed(str(error))
            await self._payments.save(payment)
            return

        try:
            await self._ledger.credit(
                payment.destination_account_id,
                payment.amount,
                _step_reference(payment.id, "credit"),
            )
        except LedgerOperationError as credit_error:
            await self._compensate(payment, credit_error)
            return

        payment.mark_completed()
        await self._payments.save(payment)

    # Devuelve el dinero a la cuenta de origen. El motivo guardado siempre incluye
    # el error del crédito; si la compensación también falla, se agregan ambos.
    async def _compensate(self, payment: Payment, credit_error: LedgerOperationError) -> None:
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


class CreatePaymentUseCase:
    """Crea un pago idempotente y ejecuta la saga; devuelve el pago ya en estado final."""

    def __init__(
        self,
        payments: PaymentRepository,
        ledger: LedgerGateway,
        lock: IdempotencyLock,
        publisher: PaymentEventPublisher,
    ) -> None:
        self._payments = payments
        self._saga = PaymentSaga(payments, ledger, publisher)
        self._lock = lock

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

        # El lock se toma DESPUÉS de validar la entrada (una entrada inválida no lo
        # ocupa) y se libera siempre: un fallo inesperado no debe dejarlo tomado.
        token = await self._lock.acquire(idempotency_key)
        if token is None:
            raise RequestInProgressError(
                f"A request with Idempotency-Key {idempotency_key!r} is already in progress"
            )
        try:
            existing = await self._payments.get_by_idempotency_key(idempotency_key)
            if existing is not None:
                return CreatePaymentResult(self._replay(existing, payment), created=False)

            await self._payments.save(payment)
            return CreatePaymentResult(await self._saga.run(payment), created=True)
        finally:
            await self._lock.release(idempotency_key, token)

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


# Contrato mínimo de la recuperación (ISP): solo lectura, definido junto a quien lo usa.
class PendingPaymentFinder(Protocol):
    async def get_by_id(self, payment_id: UUID) -> Payment | None:
        """Devuelve el pago, o None si no existe."""
        ...

    async def list_pending_older_than(self, cutoff: datetime, limit: int) -> list[Payment]:
        """Pagos PENDING creados antes de `cutoff`, los más viejos primero, hasta `limit`."""
        ...


# frozen=True: resumen de una corrida, no cambia después de construirse.
@dataclass(frozen=True)
class RecoveryResult:
    found: int  # PENDING huérfanos encontrados
    resumed: int  # saga reanudada sin errores inesperados (el pago pudo terminar FAILED, etc.)
    errors: int  # pagos cuya reanudación lanzó una excepción inesperada
    skipped: int = 0  # pagos tomados por otro proceso o que ya no estaban PENDING


class RecoverPendingPaymentsUseCase:
    """Reanuda la saga de los pagos PENDING más viejos que un umbral."""

    def __init__(
        self, finder: PendingPaymentFinder, saga: PaymentSaga, lock: IdempotencyLock
    ) -> None:
        self._finder = finder
        self._saga = saga
        self._lock = lock

    async def execute(self, older_than: timedelta, limit: int = 100) -> RecoveryResult:
        cutoff = datetime.now(UTC) - older_than
        pending = await self._finder.list_pending_older_than(cutoff, limit)
        resumed = errors = skipped = 0
        for payment in pending:
            # Un pago que falla de forma inesperada no debe frenar al resto del lote:
            # se cuenta y se sigue; volverá a aparecer en la próxima corrida.
            try:
                if await self._resume(payment):
                    resumed += 1
                else:
                    skipped += 1
            except Exception:
                logger.exception("Could not recover payment %s", payment.id)
                errors += 1
        return RecoveryResult(len(pending), resumed, errors, skipped)

    # False: no le toca a este proceso (lock ocupado o pago ya resuelto).
    async def _resume(self, payment: Payment) -> bool:
        token = await self._lock.acquire(payment.idempotency_key)
        if token is None:
            return False
        try:
            # Se relee con el lock tomado: otro proceso pudo terminarlo después de la
            # consulta del lote.
            current = await self._finder.get_by_id(payment.id)
            if current is None or current.status is not PaymentStatus.PENDING:
                return False
            await self._saga.run(current)
            return True
        finally:
            await self._lock.release(payment.idempotency_key, token)


# Los dos casos de uso comparten un repositorio, y por tanto una transacción: se
# agrupan para que el composition root arme una unidad de trabajo por request.
@dataclass(frozen=True)
class PaymentUseCases:
    create: CreatePaymentUseCase
    get: GetPaymentUseCase
