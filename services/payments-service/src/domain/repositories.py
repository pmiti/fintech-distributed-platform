"""Contratos del dominio: repositorio de pagos, gateway del ledger, lock y publicador.

RESPONSABILIDAD (capa: domain)
Definir QUÉ necesita el negocio de la persistencia, del ledger, de un lock de requests
en curso y de la publicación de eventos, sin decir CÓMO se implementa (base de datos,
HTTP, Redis, cola, memoria).

POO / SOLID
- D: el dominio define los contratos y la infraestructura se adapta a ellos
  (InMemoryPaymentRepository y FakeLedgerGateway hoy; Postgres y un cliente HTTP
  después).
- typing.Protocol (polimorfismo sin herencia): una clase cumple el protocolo si
  tiene métodos con firmas compatibles, sin declararlo ni heredar de él.
- I: son protocolos separados porque son razones de cambio distintas (persistencia,
  servicio externo, exclusión mutua). IdempotencyLock tiene solo dos métodos y
  PaymentEventPublisher uno.
  PaymentRepository sigue siendo uno solo (no se parte en Reader/Writer como en ledger-service) porque aún no hay un
  consumidor que necesite solo una mitad.

NOTAS
"Protocol es duck typing verificable por mypy (make typecheck lo ejecuta). En
ejecución Python no comprueba nada; con ABC exigiría herencia explícita. Elegí
Protocol para que los adaptadores no dependan de una clase base".
Nota: LedgerGateway lanza LedgerOperationError ante cualquier fallo del ledger. El
ledger-service deduplica por reference_id (UNIQUE): quien llama debe enviar un
reference_id determinístico por paso para que un reintento no repita el movimiento
(ver CreatePaymentUseCase). PaymentRepository.save() lanza
DuplicateIdempotencyKeyError si otra transacción ya guardó esa clave.
IdempotencyLock es un lock con vencimiento: acquire() devuelve un token o None si otro
request ya lo tiene, y release() solo libera si el token es el propio. Es una mejora
de la respuesta, no la garantía: la unicidad la da PostgreSQL (UNIQUE).
PaymentEventPublisher se llama después de confirmar el estado final: si falla o el
proceso cae antes, el evento se pierde (no hay outbox).
"""

from typing import Protocol
from uuid import UUID

from src.domain.entities import Payment
from src.domain.events import PaymentEvent
from src.domain.value_objects import Money


# async desde el contrato: encaja con SQLAlchemy async y con un cliente HTTP async.
class PaymentRepository(Protocol):
    async def get_by_id(self, payment_id: UUID) -> Payment | None:
        """Devuelve el pago, o None si no existe."""
        ...

    async def get_by_idempotency_key(self, idempotency_key: str) -> Payment | None:
        """Devuelve el pago creado con esa clave, o None si la clave es nueva."""
        ...

    async def save(self, payment: Payment) -> None:
        """Inserta o actualiza el pago.

        Lanza DuplicateIdempotencyKeyError si otro pago ya usa su clave.
        """
        ...


class LedgerGateway(Protocol):
    async def debit(self, account_id: UUID, amount: Money, reference_id: UUID) -> None:
        """Debita la cuenta. Lanza LedgerOperationError si el ledger no puede."""
        ...

    async def credit(self, account_id: UUID, amount: Money, reference_id: UUID) -> None:
        """Acredita la cuenta. Lanza LedgerOperationError si el ledger no puede."""
        ...


# Lock con vencimiento por clave de idempotencia. Nunca es la fuente de verdad: si el
# backend falla, la implementación debe dejar pasar (fail-open) y no lanzar.
class IdempotencyLock(Protocol):
    async def acquire(self, key: str) -> str | None:
        """Devuelve un token si tomó el lock, o None si otro request ya lo tiene."""
        ...

    async def release(self, key: str, token: str) -> None:
        """Libera el lock solo si sigue siendo de `token` (no pisa el de otro request)."""
        ...


class PaymentEventPublisher(Protocol):
    async def publish(self, event: PaymentEvent) -> None:
        """Publica el resultado de un pago ya confirmado. Puede lanzar si el envío falla."""
        ...
