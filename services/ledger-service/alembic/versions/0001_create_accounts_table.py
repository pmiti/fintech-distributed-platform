"""create accounts table

Revision ID: 0001
Revises:
Create Date: 2026-11-27 14:56:05.657298

RESPONSABILIDAD (entorno: migración de esquema)
Crea la tabla accounts.

POO / SOLID
No define clases. S: una revisión representa un único cambio de esquema.

EN LA ENTREVISTA
"El dinero se guarda como NUMERIC(18,2), nunca float, y el CHECK balance >= 0 es
defensa en profundidad. La migración describe el esquema en ese momento y no
importa los modelos: así sigue funcionando aunque los modelos cambien".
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
    op.create_table(
        "accounts",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("balance", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.CheckConstraint("balance >= 0", name=op.f("ck_accounts_balance_non_negative")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounts")),
    )


# Revierte upgrade(). En una base con datos, drop_table los borra.
def downgrade() -> None:
    op.drop_table("accounts")
