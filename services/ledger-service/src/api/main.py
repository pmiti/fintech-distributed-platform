"""Composition root: construye la app FastAPI y conecta sus dependencias.

Se ejecuta con: uvicorn --factory src.api.main:create_app

RESPONSABILIDAD (capa: api)
Crear las implementaciones concretas y conectarlas.

POO / SOLID (mapa del servicio, con ejemplos)
- S: capas separadas: router (routes.py), servicio (use_cases.py) y repositorio.
- O: las reglas de validación y el mapeo de errores se extienden en un solo lugar.
- L: los repositorios son intercambiables para AccountService.
- I: protocolos pequeños (AccountReader, AccountWriter).
- D: inyección de dependencias; aquí se decide que el repositorio es PostgreSQL.
  Es el único módulo que conecta las implementaciones concretas.
- Factory: create_app() permite que importar el módulo no exija variables de
  entorno y que cada test cree su app con su propia configuración.

FLUJO DE UN REQUEST
middleware (Correlation-ID) -> router (valida con Pydantic) -> provide_session
abre la transacción -> AccountService -> PostgresAccountRepository -> COMMIT ->
respuesta.

EN LA ENTREVISTA
"No uso un framework de DI aparte: me alcanza con Depends de FastAPI y closures
dentro de la factory".
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.errors import register_exception_handlers
from src.api.middleware import CorrelationIdMiddleware
from src.api.routes import create_router
from src.application.use_cases import AccountService
from src.infrastructure.config import Settings, get_settings
from src.infrastructure.database import (
    create_engine,
    create_session_factory,
    is_database_available,
)
from src.infrastructure.logging import configure_logging
from src.infrastructure.postgres_repository import PostgresAccountRepository


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.service_name, settings.log_level)
    engine = create_engine(settings)
    session_factory = create_session_factory(engine)

    async def provide_session() -> AsyncIterator[AsyncSession]:
        """Una transacción por request: COMMIT si va bien, ROLLBACK si hay excepción.

        begin() controla la transacción; mientras sigue abierta, se mantiene el
        bloqueo de fila.
        """
        async with session_factory.begin() as session:
            yield session

    def provide_account_service(
        # scope="function" hace COMMIT ANTES de enviar la respuesta. Con el scope
        # por defecto ("request"), el cliente podría recibir 200 y el commit
        # fallar después.
        session: Annotated[AsyncSession, Depends(provide_session, scope="function")],
    ) -> AccountService:
        # La misma instancia cumple ambos contratos y comparte la sesión (transacción).
        repository = PostgresAccountRepository(session)
        return AccountService(reader=repository, writer=repository)

    async def check_database() -> bool:
        return await is_database_available(engine, settings.health_check_timeout_seconds)

    # lifespan: lo anterior a yield sería el arranque; lo posterior cierra el pool al
    # apagar.
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await engine.dispose()

    app = FastAPI(title=settings.service_name, lifespan=lifespan)
    app.state.engine = engine
    # Se ensamblan middleware, manejadores de error y rutas.
    app.add_middleware(CorrelationIdMiddleware)
    register_exception_handlers(app)
    app.include_router(create_router(provide_account_service, check_database))
    return app
