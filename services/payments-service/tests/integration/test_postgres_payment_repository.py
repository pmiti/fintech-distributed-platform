"""Tests de integración de PostgresPaymentRepository contra un PostgreSQL real.

RESPONSABILIDAD (tests de integración)
Verificar que el repositorio persiste y recupera pagos de verdad: ida y vuelta de
todos los campos, transiciones de estado, aislamiento de mutaciones no guardadas y
la restricción UNIQUE de idempotency_key (traducida a DuplicateIdempotencyKeyError)
y la consulta de PENDING viejos de la recuperación (filtro, orden y límite). Se omiten si falta TEST_DATABASE_URL.
Borran y insertan filas: apuntar SIEMPRE a una base descartable (payments_test).

POO / SOLID
- L: la fixture anota el repositorio con el Protocol PaymentRepository; si
  PostgresPaymentRepository dejara de cumplirlo, make typecheck falla.
- D: el repositorio recibe la fábrica de sesiones; no crea su conexión.

NOTAS
"Un fake en memoria no prueba el SQL, los tipos NUMERIC/timestamptz ni el UNIQUE;
por eso hay tests contra Postgres real. Cada operación del repositorio abre su propia
transacción: tras save() el dato ya es durable, que es lo que necesita la saga".

CÓMO CORRERLOS (desde services/payments-service, con docker compose up -d payments-db)
    make test-integration
conftest.py migra payments_test antes del primer test.
"""

import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from src.application.use_cases import PendingPaymentFinder
from src.domain.entities import Payment, PaymentStatus
from src.domain.exceptions import DuplicateIdempotencyKeyError
from src.domain.repositories import PaymentRepository
from src.domain.value_objects import Money
from src.infrastructure.config import Settings
from src.infrastructure.database import create_engine, create_session_factory
from src.infrastructure.postgres_repository import PostgresPaymentRepository

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL not set")


@pytest.fixture
async def session_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    assert DATABASE_URL
    engine: AsyncEngine = create_engine(Settings(database_url=DATABASE_URL))
    # Base descartable: se vacía la tabla para que cada test parta de cero.
    async with engine.begin() as connection:
        await connection.execute(text("TRUNCATE TABLE payments"))
    yield create_session_factory(engine)
    await engine.dispose()


def new_payment(idempotency_key: str | None = None) -> Payment:
    return Payment(
        payment_id=uuid4(),
        idempotency_key=idempotency_key or f"key-{uuid4()}",
        source_account_id=uuid4(),
        destination_account_id=uuid4(),
        amount=Money(Decimal("125.50"), "USD"),
    )


# El repositorio abre una transacción por operación: el commit hace durable el cambio
# y la lectura siguiente va a la base, no a la memoria de una sesión.
async def save(factory: async_sessionmaker[AsyncSession], payment: Payment) -> None:
    repository: PaymentRepository = PostgresPaymentRepository(factory)
    await repository.save(payment)


async def load_by_id(factory: async_sessionmaker[AsyncSession], payment_id: UUID) -> Payment | None:
    repository: PaymentRepository = PostgresPaymentRepository(factory)
    return await repository.get_by_id(payment_id)


async def load_by_key(factory: async_sessionmaker[AsyncSession], key: str) -> Payment | None:
    repository: PaymentRepository = PostgresPaymentRepository(factory)
    return await repository.get_by_idempotency_key(key)


async def test_saves_and_loads_new_payment_by_id(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    payment = new_payment()
    await save(session_factory, payment)

    loaded = await load_by_id(session_factory, payment.id)

    assert loaded is not None
    assert loaded is not payment  # copia reconstruida desde la fila
    assert loaded.id == payment.id
    assert loaded.idempotency_key == payment.idempotency_key
    assert loaded.source_account_id == payment.source_account_id
    assert loaded.destination_account_id == payment.destination_account_id
    assert loaded.amount == Money(Decimal("125.50"), "USD")
    assert loaded.status is PaymentStatus.PENDING
    assert loaded.failure_reason is None
    # timestamptz conserva el instante exacto (microsegundos) y la zona UTC.
    assert loaded.created_at == payment.created_at
    assert loaded.updated_at == payment.updated_at


async def test_loads_payment_by_idempotency_key(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    payment = new_payment("order-42")
    await save(session_factory, payment)

    loaded = await load_by_key(session_factory, "order-42")

    assert loaded is not None
    assert loaded.id == payment.id


async def test_returns_none_when_payment_does_not_exist(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    assert await load_by_id(session_factory, uuid4()) is None
    assert await load_by_key(session_factory, "unknown-key") is None


async def test_updates_status_to_completed(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    payment = new_payment()
    await save(session_factory, payment)

    stored = await load_by_id(session_factory, payment.id)
    assert stored is not None
    stored.mark_completed()
    await save(session_factory, stored)

    reloaded = await load_by_id(session_factory, payment.id)
    assert reloaded is not None
    assert reloaded.status is PaymentStatus.COMPLETED
    assert reloaded.failure_reason is None
    assert reloaded.updated_at == stored.updated_at
    assert reloaded.created_at == payment.created_at  # created_at no cambia


async def test_updates_status_to_compensated_with_reason(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    payment = new_payment()
    await save(session_factory, payment)

    stored = await load_by_id(session_factory, payment.id)
    assert stored is not None
    stored.mark_compensated("Credit failed, debit reverted")
    await save(session_factory, stored)

    reloaded = await load_by_id(session_factory, payment.id)
    assert reloaded is not None
    assert reloaded.status is PaymentStatus.COMPENSATED
    assert reloaded.failure_reason == "Credit failed, debit reverted"


async def test_update_does_not_create_a_second_row(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    payment = new_payment()
    await save(session_factory, payment)
    payment.mark_failed("Debit rejected")
    await save(session_factory, payment)  # mismo id: merge hace UPDATE, no INSERT

    async with session_factory() as session:
        count = (await session.execute(text("SELECT count(*) FROM payments"))).scalar_one()
    assert count == 1


async def test_unsaved_local_mutation_is_not_persisted(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    payment = new_payment()
    await save(session_factory, payment)

    stored = await load_by_id(session_factory, payment.id)
    assert stored is not None
    stored.mark_completed()  # sin save(): el cambio es solo local

    reloaded = await load_by_id(session_factory, payment.id)
    assert reloaded is not None
    assert reloaded.status is PaymentStatus.PENDING


async def test_duplicate_idempotency_key_violates_unique_constraint(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    first = new_payment("same-key")
    second = new_payment("same-key")  # otro id, misma clave
    await save(session_factory, first)

    with pytest.raises(DuplicateIdempotencyKeyError):
        await save(session_factory, second)

    # El rollback dejó intacto el primer pago y no se insertó el segundo.
    kept = await load_by_key(session_factory, "same-key")
    assert kept is not None
    assert kept.id == first.id
    assert await load_by_id(session_factory, second.id) is None


# --- Consulta de PENDING viejos (recuperación) ---------------------------------
def aged_payment(key: str, age: timedelta, status: PaymentStatus) -> Payment:
    created = datetime.now(UTC) - age
    return Payment.restore(
        payment_id=uuid4(),
        idempotency_key=key,
        source_account_id=uuid4(),
        destination_account_id=uuid4(),
        amount=Money(Decimal("10.00"), "USD"),
        status=status,
        failure_reason=None,
        created_at=created,
        updated_at=created,
    )


async def test_lists_only_old_pending_payments_oldest_first(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    pending = PaymentStatus.PENDING
    old = aged_payment("old", timedelta(hours=2), pending)
    older = aged_payment("older", timedelta(hours=3), pending)
    for payment in (
        old,
        older,
        aged_payment("recent", timedelta(minutes=1), pending),
        aged_payment("done", timedelta(hours=5), PaymentStatus.COMPLETED),
    ):
        await save(session_factory, payment)

    finder: PendingPaymentFinder = PostgresPaymentRepository(session_factory)
    found = await finder.list_pending_older_than(datetime.now(UTC) - timedelta(minutes=5), 10)

    assert [payment.id for payment in found] == [older.id, old.id]


async def test_list_pending_respects_the_limit(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    oldest = aged_payment("a", timedelta(hours=3), PaymentStatus.PENDING)
    for payment in (oldest, aged_payment("b", timedelta(hours=2), PaymentStatus.PENDING)):
        await save(session_factory, payment)

    finder: PendingPaymentFinder = PostgresPaymentRepository(session_factory)
    found = await finder.list_pending_older_than(datetime.now(UTC), 1)

    assert [payment.id for payment in found] == [oldest.id]
