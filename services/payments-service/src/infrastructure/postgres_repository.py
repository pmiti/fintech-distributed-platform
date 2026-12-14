"""Implementación PostgreSQL del repositorio de pagos.

RESPONSABILIDAD (capa: infrastructure)
Cargar y guardar Payment en la tabla payments traduciendo entre la entidad de
dominio y el modelo ORM.

POO / SOLID
- Protocol sin herencia: la clase no hereda de PaymentRepository, pero sus firmas
  coinciden y eso basta (los tests la asignan a una variable anotada con el
  protocolo, y mypy lo verifica).
- L: los casos de uso pueden usar esta clase o InMemoryPaymentRepository sin cambios.
- D: depende de las abstracciones y entidades del dominio, nunca al revés.
- S: solo persistencia; las reglas del pago viven en Payment y Money.
- Patrón Repository + Data Mapper (_to_entity / _to_model).

EN LA ENTREVISTA
- Nunca hace commit: la transacción es de quien lo invoca (unidad de trabajo). save()
  hace flush() para que un error de la base, como la violación del UNIQUE de
  idempotency_key, salte ahí y no en un commit lejano.
- save() usa merge(): INSERT si el id no existe y UPDATE si existe. Devuelve una
  entidad nueva en cada lectura: mutar un Payment sin llamar a save() no se persiste.
- Idempotencia: get_by_idempotency_key() es el chequeo previo (camino feliz); el
  UNIQUE es la red de seguridad cuando dos requests con la misma clave compiten.
- Traducción de errores: la violación UNIQUE (SQLSTATE 23505) se convierte en
  DuplicateIdempotencyKeyError, para que la capa api no dependa de SQLAlchemy. Quien
  orquesta decide qué hacer (la api reintenta en una transacción nueva y devuelve el
  pago ganador). Tras ese error la transacción de PostgreSQL queda abortada: hay que
  hacer rollback, no seguir usando la sesión.
Límites: no hay bloqueo optimista, así que si dos escrituras concurrentes tocan el
mismo pago gana la última.
"""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.domain.entities import Payment, PaymentStatus
from src.domain.exceptions import DuplicateIdempotencyKeyError
from src.domain.value_objects import Money
from src.infrastructure.models import PaymentModel


# Código SQLSTATE estándar de PostgreSQL para una violación de restricción UNIQUE.
_UNIQUE_VIOLATION = "23505"


class PostgresPaymentRepository:
    """Cumple PaymentRepository sin heredar de él."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, payment_id: UUID) -> Payment | None:
        # session.get() consulta por clave primaria (y usa el identity map si ya la
        # cargó); el id viaja como parámetro vinculado, sin riesgo de inyección SQL.
        model = await self._session.get(PaymentModel, payment_id)
        return None if model is None else self._to_entity(model)

    async def get_by_idempotency_key(self, idempotency_key: str) -> Payment | None:
        statement = select(PaymentModel).where(
            PaymentModel.idempotency_key == idempotency_key
        )
        model = (await self._session.execute(statement)).scalar_one_or_none()
        return None if model is None else self._to_entity(model)

    async def save(self, payment: Payment) -> None:
        # merge() decide entre INSERT y UPDATE según la clave primaria.
        await self._session.merge(self._to_model(payment))
        try:
            await self._session.flush()  # envía el SQL ya, sin commit: los errores saltan aquí
        except IntegrityError as error:
            # 23505 = unique_violation. Otras violaciones (p. ej. NOT NULL) son bugs y
            # se propagan sin traducir.
            if getattr(error.orig, "sqlstate", None) == _UNIQUE_VIOLATION:
                raise DuplicateIdempotencyKeyError(
                    f"Idempotency key {payment.idempotency_key!r} is already in use"
                ) from error
            raise

    @staticmethod
    def _to_entity(model: PaymentModel) -> Payment:
        # restore() reconstruye la entidad sin exponer setters de estado.
        return Payment.restore(
            payment_id=model.id,
            idempotency_key=model.idempotency_key,
            source_account_id=model.source_account_id,
            destination_account_id=model.destination_account_id,
            amount=Money(model.amount, model.currency),
            status=PaymentStatus(model.status),
            failure_reason=model.failure_reason,
            created_at=model.created_at,
            updated_at=model.updated_at,
        )

    @staticmethod
    def _to_model(payment: Payment) -> PaymentModel:
        return PaymentModel(
            id=payment.id,
            idempotency_key=payment.idempotency_key,
            source_account_id=payment.source_account_id,
            destination_account_id=payment.destination_account_id,
            amount=payment.amount.amount,
            currency=payment.amount.currency,
            status=payment.status.value,
            failure_reason=payment.failure_reason,
            created_at=payment.created_at,
            updated_at=payment.updated_at,
        )
