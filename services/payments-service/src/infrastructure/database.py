"""Engine y fábrica de sesiones de SQLAlchemy 2.0 async.

RESPONSABILIDAD (capa: infrastructure)
Crear la conexión a PostgreSQL, la fábrica de sesiones y comprobar la disponibilidad.

POO / SOLID
- S: solo gestiona la conectividad; no contiene consultas de negocio.
- D: las funciones reciben Settings y el engine como parámetros (sin globales), y el
  composition root decide cuándo crearlos.

EN LA ENTREVISTA
"Hay un engine por proceso, que administra el pool, y una AsyncSession por unidad de
trabajo. La sesión no se comparte entre tareas asyncio concurrentes".
Health check: SELECT 1 con timeout, para que un /health no quede colgado si la base no
responde.
"""

import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from src.infrastructure.config import Settings


def create_engine(settings: Settings) -> AsyncEngine:
    """Construye el engine. No abre conexiones hasta la primera consulta."""
    return create_async_engine(
        settings.database_url,
        pool_pre_ping=True,  # descarta conexiones muertas (p. ej. Postgres reiniciado)
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    # expire_on_commit=False: por defecto los atributos expiran tras el commit y al
    # leerlos se dispara I/O implícito, que en async falla (MissingGreenlet).
    return async_sessionmaker(engine, expire_on_commit=False)


async def is_database_available(engine: AsyncEngine, timeout_seconds: float) -> bool:
    async def ping() -> None:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    # El timeout evita que el health check quede colgado si la base no responde.
    try:
        await asyncio.wait_for(ping(), timeout=timeout_seconds)
    except Exception:  # para un health check, cualquier fallo es "no disponible"
        return False
    return True
