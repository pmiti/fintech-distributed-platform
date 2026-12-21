"""create ledger_operations table

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-11 10:00:00.000000

RESPONSABILIDAD (entorno: migración de esquema)
Crea la tabla ledger_operations, que registra cada movimiento con reference_id para
que los reintentos de payments-service sean idempotentes.

POO / SOLID
No define clases. S: una revisión representa un único cambio de esquema.

EN LA ENTREVISTA
"El UNIQUE sobre reference_id es la garantía final de idempotencia: aunque falle
la lógica de la aplicación, la base no deja registrar dos veces la misma
referencia. La FK a accounts evita operaciones huérfanas. Como en 0001, la
migración no importa los modelos".
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ledger_operations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("reference_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.String(length=36), nullable=False),
        sa.Column("operation_type", sa.String(length=6), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "operation_type IN ('DEBIT', 'CREDIT')",
            name=op.f("ck_ledger_operations_operation_type_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_ledger_operations_account_id_accounts"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ledger_operations")),
    )
    # Índice único: da el UNIQUE y el acceso rápido por reference_id en un solo objeto.
    op.create_index(
        op.f("ix_ledger_operations_reference_id"),
        "ledger_operations",
        ["reference_id"],
        unique=True,
    )


# Revierte upgrade(): borra también el historial de operaciones registrado.
def downgrade() -> None:
    op.drop_index(op.f("ix_ledger_operations_reference_id"), table_name="ledger_operations")
    op.drop_table("ledger_operations")
