"""Contratos del dominio: repositorio de pagos y gateway hacia el ledger.

RESPONSABILIDAD (capa: domain)
Definir QUÉ necesita el negocio de la persistencia y del ledger, sin decir CÓMO se
implementa (base de datos, HTTP, memoria).

POO / SOLID
- D: el dominio define los contratos y la infraestructura se adapta a ellos
  (InMemoryPaymentRepository y FakeLedgerGateway hoy; Postgres y un cliente HTTP
  después).
- typing.Protocol (polimorfismo sin herencia): una clase cumple el protocolo si
  tiene métodos con firmas compatibles, sin declararlo ni heredar de él.
- I: son dos protocolos separados porque son dos razones de cambio distintas
  (persistencia vs. servicio externo). PaymentRepository sigue siendo uno solo
  (no se parte en Reader/Writer como en ledger-service) porque aún no hay un
  consumidor que necesite solo una mitad.

EN LA ENTREVISTA
"Protocol es duck typing verificable por mypy (make typecheck lo ejecuta). En
ejecución Python no comprueba nada; con ABC exigiría herencia explícita. Elegí
Protocol para que los adaptadores no dependan de una clase base".
Nota: LedgerGateway lanza LedgerOperationError ante cualquier fallo del ledger. Las
operaciones aún no son idempotentes en el ledger: reference_id viaja para que se
pueda deduplicar más adelante, pero hoy un reintento aplicaría el movimiento dos
veces.
"""

from typing import Protocol
from uuid import UUID

from src.domain.entities import Payment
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
        """Inserta o actualiza el pago."""
        ...


class LedgerGateway(Protocol):
    async def debit(self, account_id: UUID, amount: Money, reference_id: UUID) -> None:
        """Debita la cuenta. Lanza LedgerOperationError si el ledger no puede."""
        ...

    async def credit(self, account_id: UUID, amount: Money, reference_id: UUID) -> None:
        """Acredita la cuenta. Lanza LedgerOperationError si el ledger no puede."""
        ...
