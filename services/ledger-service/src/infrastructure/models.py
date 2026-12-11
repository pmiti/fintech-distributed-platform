"""Modelos ORM: detalles de persistencia, separados de las entidades de dominio.

RESPONSABILIDAD (capa: infrastructure)
Describir el esquema de las tablas accounts y ledger_operations en SQLAlchemy 2.0.

POO / SOLID
- Herencia: AccountModel y LedgerOperationModel heredan de Base (DeclarativeBase), que registra la tabla
  en Base.metadata; Alembic usa ese metadata.
- S: AccountModel describe cómo se guarda; Account define cómo se comporta.
- D: la precisión de la columna se toma de las constantes del dominio (Money); la
  infraestructura se adapta a la regla de negocio, no al revés.

EN LA ENTREVISTA
"Modelo ORM no es entidad de dominio. Separarlos cuesta una traducción en el
repositorio, pero el dominio no queda atado al esquema ni a SQLAlchemy".
"""

from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    MetaData,
    Numeric,
    String,
    Uuid,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from src.domain.value_objects import AMOUNT_PRECISION, AMOUNT_SCALE

# naming_convention: nombres de constraints predecibles para migraciones futuras.
NAMING_CONVENTION = {
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "pk": "pk_%(table_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ix": "ix_%(table_name)s_%(column_0_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class AccountModel(Base):
    __tablename__ = "accounts"
    __table_args__ = (
        # Defensa en profundidad: la base rechaza saldos negativos aunque alguien
        # escriba sin pasar por el dominio. No evita el lost update.
        CheckConstraint("balance >= 0", name="balance_non_negative"),
    )

    # Sintaxis 2.0: Mapped[...] da el tipo al type checker y mapped_column la columna.
    # String(36) es el largo de un UUID en texto.
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    # NUMERIC es decimal exacto y SQLAlchemy lo entrega como Decimal; nunca FLOAT.
    # Si cambian AMOUNT_PRECISION/AMOUNT_SCALE hace falta una migración de Alembic.
    balance: Mapped[Decimal] = mapped_column(
        Numeric(AMOUNT_PRECISION, AMOUNT_SCALE), nullable=False
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False)


# Una fila por movimiento con reference_id. El UNIQUE sobre reference_id es la red
# de seguridad final de la idempotencia: aunque falle el chequeo del caso de uso, la
# base impide registrar el mismo reference_id dos veces.
class LedgerOperationModel(Base):
    __tablename__ = "ledger_operations"
    __table_args__ = (
        CheckConstraint(
            "operation_type IN ('DEBIT', 'CREDIT')", name="operation_type_valid"
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    # unique=True + index=True: SQLAlchemy crea un índice único, que ya sirve para
    # buscar por reference_id.
    reference_id: Mapped[UUID] = mapped_column(Uuid, unique=True, index=True)
    account_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("accounts.id"), nullable=False
    )
    operation_type: Mapped[str] = mapped_column(String(6), nullable=False)
    amount: Mapped[Decimal] = mapped_column(
        Numeric(AMOUNT_PRECISION, AMOUNT_SCALE), nullable=False
    )
    # timezone=True guarda timestamptz; la hora se fija en UTC desde la aplicación.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
