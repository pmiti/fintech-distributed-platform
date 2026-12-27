"""Adaptadores del lock de request en curso: Redis y uno que no hace nada.

RESPONSABILIDAD (capa: infrastructure)
Implementar IdempotencyLock. RedisIdempotencyLock toma un lock con vencimiento por clave
de idempotencia (SET NX EX); NullIdempotencyLock siempre deja pasar y se usa cuando no
hay Redis configurado.

POO / SOLID
- L: ambos sustituyen a un IdempotencyLock sin cambiar el caso de uso; también lo hace
  InMemoryIdempotencyLock en los tests.
- D: RedisIdempotencyLock recibe el cliente ya creado (con sus timeouts) por el
  constructor; no lee Settings ni abre conexiones por su cuenta.
- Protocol sin herencia: cumplen el contrato por sus firmas (mypy lo verifica).
- S: solo exclusión mutua por clave; no sabe nada de pagos.

NOTAS
"El lock es una mejora de la respuesta, no la garantía: la unicidad la da el UNIQUE de
PostgreSQL. Por eso es fail-open: si Redis no responde, acquire() devuelve un token y el
request sigue sin lock, y release() ignora el error. Un Redis caído no tumba los pagos".
- acquire(): SET clave token NX EX ttl. NX lo hace atómico (solo uno lo consigue) y EX
  evita que un proceso caído deje la clave tomada para siempre.
- release(): compara y borra en un script Lua, que Redis ejecuta de forma atómica. Con
  GET + DEL por separado, si el lock venció y lo tomó otro request entre ambos
  comandos, se borraría el lock ajeno.
- El token es un uuid4 por intento: identifica al dueño del lock.
Límites: el ttl debe ser mayor que lo máximo que puede tardar una saga (ver
Settings.idempotency_lock_ttl_seconds); si vence antes, otro request puede entrar y el
UNIQUE lo resuelve como antes. Es una sola instancia de Redis: no se usa Redlock.
Con Redis caído, cada acquire() espera hasta el timeout del cliente antes de seguir.
"""

import logging
from uuid import uuid4

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

# Borra la clave solo si su valor es el token del dueño; devuelve 1 si la borró.
_RELEASE_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""

_KEY_PREFIX = "idempotency-lock:"


class RedisIdempotencyLock:
    """Cumple IdempotencyLock sin heredar de él."""

    def __init__(self, client: Redis, ttl_seconds: int) -> None:
        self._client = client
        self._ttl_seconds = ttl_seconds

    async def acquire(self, key: str) -> str | None:
        token = uuid4().hex
        try:
            taken = await self._client.set(_KEY_PREFIX + key, token, nx=True, ex=self._ttl_seconds)
        except RedisError as error:
            # Fail-open: sin Redis no hay lock, pero el pago sigue (PostgreSQL protege).
            logger.warning("Idempotency lock unavailable", extra={"error": type(error).__name__})
            return token
        return token if taken else None

    async def release(self, key: str, token: str) -> None:
        try:
            await self._client.eval(_RELEASE_SCRIPT, 1, _KEY_PREFIX + key, token)
        except RedisError as error:
            # Si no se pudo liberar, el vencimiento lo hace solo.
            logger.warning("Idempotency lock release failed", extra={"error": type(error).__name__})


class NullIdempotencyLock:
    """Cumple IdempotencyLock sin proteger nada: para correr sin Redis."""

    async def acquire(self, key: str) -> str | None:
        return "no-lock"

    async def release(self, key: str, token: str) -> None:
        return None
