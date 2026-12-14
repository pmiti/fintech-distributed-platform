"""Modelo ORM de pagos: detalle de persistencia, separado de la entidad Payment.

RESPONSABILIDAD (capa: infrastructure)
Describir el esquema de la tabla payments en SQLAlchemy 2.0.

POO / SOLID
- Herencia: PaymentModel hereda de Base (DeclarativeBase), que registra la tabla en
  Base.metadata; Alembic usa ese metadata.
- S: PaymentModel describe cómo se guarda; Payment define cómo se comporta.
- D: la precisión de amount se toma de las constantes del dominio (Money); la
  infraestructura se adapta a la regla de negocio, no al revés.

EN LA ENTREVISTA
"Modelo ORM no es entidad de dominio. Separarlos cuesta una traducción en el
repositorio, pero el dominio no queda atado al esquema ni a SQLAlchemy".
Límites: status es String(32) sin CHECK (la validez la garantiza el enum
PaymentStatus del dominio); las cuentas son UUID sin clave foránea porque viven en
otra base (la del ledger-service).
"""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import DateTime, MetaData, Numeric, String, Text, Uuid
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


class PaymentModel(Base):
    __tablename__ = "payments"

    # Sintaxis 2.0: Mapped[...] da el tipo al type checker y mapped_column la columna.
    # Uuid: tipo nativo uuid en PostgreSQL; el id lo genera el dominio, no la base.
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    # unique=True + index=True: SQLAlchemy crea un índice único, que garantiza una
    # sola fila por clave (red de seguridad final de la idempotencia, aunque dos
    # requests concurrentes pasen el chequeo previo) y sirve para buscar por clave.
    idempotency_key: Mapped[str] = mapped_column(
        String(255), unique=True, index=True, nullable=False
    )
    source_account_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    destination_account_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    # NUMERIC es decimal exacto y SQLAlchemy lo entrega como Decimal; nunca FLOAT.
    # Si cambian AMOUNT_PRECISION/AMOUNT_SCALE hace falta una migración de Alembic.
    amount: Mapped[Decimal] = mapped_column(
        Numeric(AMOUNT_PRECISION, AMOUNT_SCALE), nullable=False
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # timezone=True guarda timestamptz; el dominio ya entrega datetimes aware en UTC.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
