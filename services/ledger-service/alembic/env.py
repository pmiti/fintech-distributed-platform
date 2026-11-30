"""Entorno de Alembic (async). La URL de la base sale de la configuración de la app.

RESPONSABILIDAD (entorno: migraciones)
Conectar Alembic con los modelos y la base. Alembic es el control de versiones del
esquema: cada revisión tiene upgrade()/downgrade() y la tabla alembic_version
guarda cuál está aplicada.

POO / SOLID
- S: solo configura y ejecuta migraciones.
- D: reutiliza get_settings(); no hay credenciales en alembic.ini.

EN LA ENTREVISTA
"--autogenerate compara Base.metadata con la base real y propone la migración;
siempre la reviso a mano, porque un rename aparece como drop + add y se perderían
datos. 'alembic check' avisa si cambiaron los modelos y falta una migración".

NUEVA MIGRACIÓN (con DATABASE_URL apuntando a una base al día)
    uv run alembic revision --autogenerate -m "description"
"""

import asyncio
from logging.config import fileConfig

from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from alembic import context
from src.infrastructure.config import get_settings
from src.infrastructure.models import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# El esquema "deseado" contra el que compara autogenerate.
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Modo offline: emite el SQL sin conectar (alembic upgrade head --sql)."""
    context.configure(
        url=get_settings().database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    # NullPool: es un proceso de corta vida y no necesita pool.
    engine = create_async_engine(get_settings().database_url, poolclass=pool.NullPool)
    async with engine.connect() as connection:
        # La API de Alembic es síncrona; run_sync la conecta con el engine async.
        await connection.run_sync(do_run_migrations)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
