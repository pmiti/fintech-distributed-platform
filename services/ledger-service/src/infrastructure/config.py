"""Configuración tipada, cargada desde variables de entorno.

RESPONSABILIDAD (capa: infrastructure)
Leer, validar y exponer la configuración del servicio.

POO / SOLID
- Herencia: Settings extiende BaseSettings y obtiene lectura de entorno y
  validación de tipos.
- Inmutabilidad: frozen=True impide cambiar la configuración en ejecución.
- S: es el punto donde se define la configuración de la aplicación.

EN LA ENTREVISTA
"Es la práctica 12-factor: la configuración viene del entorno y no hay
credenciales en el código. Si falta DATABASE_URL, falla al arrancar (fail fast)".
"""

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # env_file es una comodidad local; las variables de entorno reales tienen prioridad.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", frozen=True)

    # Sin valor por defecto a propósito: mejor fallar que usar otra base sin avisar.
    database_url: str  # postgresql+asyncpg://user:password@host:port/dbname
    service_name: str = "ledger-service"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    db_echo: bool = False
    db_pool_size: int = 5
    db_max_overflow: int = 10
    health_check_timeout_seconds: float = 2.0


# lru_cache: Settings se construye una vez, y recién cuando alguien lo pide (no al
# importar el módulo).
@lru_cache
def get_settings() -> Settings:
    # Los valores salen del entorno. El plugin pydantic.mypy sabe que BaseSettings
    # no exige pasarlos como argumentos, por eso no hace falta un "type: ignore".
    return Settings()
