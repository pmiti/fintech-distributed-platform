"""Engine y fábrica de sesiones de SQLAlchemy 2.0 async.

RESPONSABILIDAD (capa: infrastructure)
Crear la conexión a PostgreSQL y la fábrica de sesiones.

POO / SOLID
- S: solo gestiona la conectividad; no contiene consultas de negocio.
- D: las funciones reciben Settings y el engine como parámetros (sin globales), y el
  composition root decide cuándo crearlos.

EN LA ENTREVISTA
"Hay un engine por proceso, que administra el pool, y una AsyncSession por unidad de
trabajo. La sesión no se comparte entre tareas asyncio concurrentes".
Límite: no hay health check de base todavía; llegará con la capa web (Paso 2B.2).
"""

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from src.config import Settings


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
