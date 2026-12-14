"""Configuración tipada del payments-service, cargada desde variables de entorno.

RESPONSABILIDAD (capa: infrastructure, aunque vive en la raíz de src/)
Leer, validar y exponer la configuración del servicio. Está en src/config.py (y no en
src/infrastructure/ como en ledger-service) porque la consumen tanto la
infraestructura como el futuro composition root de la capa web.

POO / SOLID
- Herencia: Settings extiende BaseSettings y obtiene lectura de entorno y validación
  de tipos.
- Inmutabilidad: frozen=True impide cambiar la configuración en ejecución.
- S: es el único punto donde se define la configuración de la aplicación.

EN LA ENTREVISTA
"Es la práctica 12-factor: la configuración viene del entorno y no hay credenciales
en el código. Si falta DATABASE_URL, el proceso falla al arrancar (fail fast) en
lugar de conectarse a una base equivocada".
ledger_service_url y ledger_timeout_seconds los consume el composition root
(src/api/main.py) para construir el httpx.AsyncClient de HttpLedgerGateway.
"""

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # env_file es una comodidad local; las variables de entorno reales tienen prioridad.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", frozen=True)

    # Sin valor por defecto a propósito: mejor fallar que usar otra base sin avisar.
    database_url: str  # postgresql+asyncpg://user:password@host:port/dbname
    service_name: str = "payments-service"
    ledger_service_url: str = "http://localhost:8001"
    ledger_timeout_seconds: float = 5.0
    health_check_timeout_seconds: float = 2.0
    # Literal: un nivel inválido (p. ej. "VERBOSE") falla al arrancar, no en el log.
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


# lru_cache: Settings se construye una vez, y recién cuando alguien lo pide (no al
# importar el módulo).
@lru_cache
def get_settings() -> Settings:
    # Los valores salen del entorno; el plugin pydantic.mypy sabe que BaseSettings no
    # exige pasarlos como argumentos, por eso no hace falta un "type: ignore".
    return Settings()
