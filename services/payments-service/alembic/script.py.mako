## Plantilla que Alembic usa para generar cada revisión (entorno: migraciones).
## POO/SOLID: no define clases; S: solo da la forma de una revisión.
## Entrevista: "una plantilla común hace que toda migración nazca con upgrade(),
## downgrade() y los apartados didácticos". Las líneas con ## no se copian.
"""${message}

Revision ID: ${up_revision}
Revises: ${down_revision | comma,n}
Create Date: ${create_date}

RESPONSABILIDAD (entorno: migración de esquema)
TODO: explicar en español qué cambia esta revisión.

POO / SOLID
TODO: principios que aplican (o por qué no aplican).

EN LA ENTREVISTA
TODO: cómo defender el cambio y qué riesgo tiene para los datos.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
${imports if imports else ""}

# Identificadores que usa Alembic.
revision: str = ${repr(up_revision)}
down_revision: Union[str, Sequence[str], None] = ${repr(down_revision)}
branch_labels: Union[str, Sequence[str], None] = ${repr(branch_labels)}
depends_on: Union[str, Sequence[str], None] = ${repr(depends_on)}


def upgrade() -> None:
    """Aplica el cambio de esquema."""
    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    """Revierte el cambio de esquema."""
    ${downgrades if downgrades else "pass"}
