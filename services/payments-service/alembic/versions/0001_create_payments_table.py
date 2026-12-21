"""create payments table

Revision ID: 0001
Revises:
Create Date: 2026-12-14 08:45:45.658694

RESPONSABILIDAD (entorno: migración de esquema)
Crea la tabla payments y su índice único sobre idempotency_key.

POO / SOLID
No define clases. S: una revisión representa un único cambio de esquema.

EN LA ENTREVISTA
"El dinero se guarda como NUMERIC(18,2), nunca float. El índice UNIQUE sobre
idempotency_key es la red de seguridad de la idempotencia: aunque dos requests
pasen el chequeo previo, la base rechaza el segundo INSERT. La migración describe
el esquema en ese momento y no importa los modelos: así sigue funcionando aunque
los modelos cambien. Riesgo: es la primera revisión, no hay datos que perder; el
downgrade borra la tabla y sus filas".
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# Identificadores que usa Alembic.
# down_revision = None: es la primera revisión de la cadena.
revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# op.f(): el nombre ya es el definitivo; no se le reaplica naming_convention.
def upgrade() -> None:
    """Aplica el cambio de esquema."""
    op.create_table(
        "payments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("source_account_id", sa.Uuid(), nullable=False),
        sa.Column("destination_account_id", sa.Uuid(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payments")),
    )
    # unique=True: el índice también impone la unicidad de la clave de idempotencia.
    op.create_index(
        op.f("ix_payments_idempotency_key"),
        "payments",
        ["idempotency_key"],
        unique=True,
    )


def downgrade() -> None:
    """Revierte el cambio de esquema. En una base con datos, borra los pagos."""
    op.drop_index(op.f("ix_payments_idempotency_key"), table_name="payments")
    op.drop_table("payments")
