"""Configuración tipada del payments-service, cargada desde variables de entorno.

RESPONSABILIDAD (capa: infrastructure)
Leer, validar y exponer la configuración del servicio. Vive en src/infrastructure/,
igual que en ledger-service, para que ambos servicios tengan la misma estructura. La
consumen database.py, el composition root (src/api/main.py), alembic/env.py y los
tests de integración; que la capa api importe de infrastructure es normal, porque el
composition root es quien conecta la infraestructura.

POO / SOLID
- Herencia: Settings extiende BaseSettings y obtiene lectura de entorno y validación
  de tipos.
- Inmutabilidad: frozen=True impide cambiar la configuración en ejecución.
- S: es el único punto donde se define la configuración de la aplicación.

NOTAS
"Es la práctica 12-factor: la configuración viene del entorno y no hay credenciales
en el código. Si falta DATABASE_URL, el proceso falla al arrancar (fail fast) en
lugar de conectarse a una base equivocada".
ledger_service_url y ledger_timeout_seconds los consume el composition root
(src/api/main.py) para construir el httpx.AsyncClient de HttpLedgerGateway; los
ledger_retry_* configuran su RetryPolicy (también en la recuperación). celery_broker_url
y recovery_* los usan el worker y beat (celery_app.py).
"""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # env_file es una comodidad local; las variables de entorno reales tienen prioridad.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", frozen=True)

    # Sin valor por defecto a propósito: mejor fallar que usar otra base sin avisar.
    database_url: str  # postgresql+asyncpg://user:password@host:port/dbname
    service_name: str = "payments-service"
    ledger_service_url: str = "http://localhost:8001"
    ledger_timeout_seconds: float = 5.0
    # Política de reintentos hacia el ledger (ver RetryPolicy). max_attempts cuenta el
    # intento inicial: 1 desactiva los reintentos. Field(ge=...) rechaza valores
    # absurdos al arrancar, no en medio de un pago.
    ledger_retry_max_attempts: int = Field(default=3, ge=1)
    ledger_retry_base_delay_seconds: float = Field(default=0.2, ge=0)
    ledger_retry_max_delay_seconds: float = Field(default=2.0, ge=0)
    # Redis es opcional: sin URL no hay lock de request en curso y el servicio funciona
    # igual. El timeout corto evita que un Redis caído demore cada pago.
    redis_url: str | None = None
    redis_timeout_seconds: float = Field(default=0.5, gt=0)
    # Debe superar lo máximo que puede tardar una saga: débito + crédito + compensación,
    # cada uno hasta 3 intentos de 5 s (~45 s) más las esperas del backoff.
    idempotency_lock_ttl_seconds: int = Field(default=60, ge=1)
    # Celery (worker y beat). La API no lo usa, por eso es opcional. Base lógica 1 de
    # Redis: separada de los locks (base 0).
    celery_broker_url: str | None = None
    # Cada cuánto Beat dispara la recuperación, antigüedad mínima de un PENDING (debe
    # superar lo que tarda una saga) y máximo de pagos por corrida.
    recovery_interval_seconds: int = Field(default=60, ge=1)
    recovery_older_than_minutes: int = Field(default=5, ge=1)
    recovery_batch_size: int = Field(default=100, ge=1)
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
