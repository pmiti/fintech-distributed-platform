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

NOTAS
- Una transacción corta por operación: recibe la fábrica de sesiones y cada método
  abre su sesión, hace COMMIT al salir y la libera. Así save(PENDING) queda durable
  ANTES de llamar al ledger y no se retiene una conexión durante el HTTP. Costo:
  ya no hay atomicidad entre varias operaciones del repositorio (cada save es
  independiente); la saga lo asume y se apoya en reference_id idempotentes.
- save() hace flush() antes del commit para que un error de la base, como la
  violación del UNIQUE de idempotency_key, salte dentro de su propio método.
- save() usa merge(): INSERT si el id no existe y UPDATE si existe. Devuelve una
  entidad nueva en cada lectura: mutar un Payment sin llamar a save() no se persiste.
- Idempotencia: get_by_idempotency_key() es el chequeo previo (camino feliz); el
  UNIQUE es la red de seguridad cuando dos requests con la misma clave compiten.
- Traducción de errores: la violación UNIQUE (SQLSTATE 23505) se convierte en
  DuplicateIdempotencyKeyError, para que la capa api no dependa de SQLAlchemy. Quien
  orquesta decide qué hacer (la api reintenta en una transacción nueva y devuelve el
  pago ganador). Tras ese error la transacción de PostgreSQL queda abortada: el
  bloque begin() hace ROLLBACK solo y la sesión se descarta.
- list_pending_older_than() cumple PendingPaymentFinder (la recuperación). Filtra por
  status y created_at en SQL, ordena por antigüedad y aplica LIMIT para acotar el lote.
  Hoy no hay índice sobre (status, created_at): con muchos pagos terminados la consulta
  recorre la tabla; si pasa a ser un problema se agrega un índice parcial WHERE
  status = 'PENDING' con una migración.
Límites: no hay bloqueo optimista, así que si dos escrituras concurrentes tocan el
mismo pago gana la última.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.domain.entities import Payment, PaymentStatus
from src.domain.exceptions import DuplicateIdempotencyKeyError
from src.domain.value_objects import Money
from src.infrastructure.models import PaymentModel

# Código SQLSTATE estándar de PostgreSQL para una violación de restricción UNIQUE.
_UNIQUE_VIOLATION = "23505"


class PostgresPaymentRepository:
    """Cumple PaymentRepository sin heredar de él."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def get_by_id(self, payment_id: UUID) -> Payment | None:
        # session.get() consulta por clave primaria; el id viaja como parámetro
        # vinculado, sin riesgo de inyección SQL. begin() cierra la transacción de
        # lectura al salir, así la conexión vuelve al pool enseguida.
        async with self._session_factory() as session, session.begin():
            model = await session.get(PaymentModel, payment_id)
            return None if model is None else self._to_entity(model)

    async def get_by_idempotency_key(self, idempotency_key: str) -> Payment | None:
        statement = select(PaymentModel).where(PaymentModel.idempotency_key == idempotency_key)
        async with self._session_factory() as session, session.begin():
            model = (await session.execute(statement)).scalar_one_or_none()
            return None if model is None else self._to_entity(model)

    async def list_pending_older_than(self, cutoff: datetime, limit: int) -> list[Payment]:
        # Los valores viajan como parámetros vinculados, igual que en las otras consultas.
        statement = (
            select(PaymentModel)
            .where(
                PaymentModel.status == PaymentStatus.PENDING.value,
                PaymentModel.created_at < cutoff,
            )
            .order_by(PaymentModel.created_at)
            .limit(limit)
        )
        async with self._session_factory() as session, session.begin():
            models = (await session.execute(statement)).scalars().all()
            return [self._to_entity(model) for model in models]

    async def save(self, payment: Payment) -> None:
        # COMMIT al salir del bloque: tras volver de save() el cambio es durable.
        try:
            async with self._session_factory() as session, session.begin():
                # merge() decide entre INSERT y UPDATE según la clave primaria.
                await session.merge(self._to_model(payment))
                await session.flush()  # envía el SQL ya: los errores saltan aquí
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
