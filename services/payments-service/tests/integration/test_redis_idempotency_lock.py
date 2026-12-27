"""Tests de integración de RedisIdempotencyLock contra un Redis real.

RESPONSABILIDAD (tests de integración)
Verificar el lock de request en curso con Redis de verdad: solo un request lo toma, se
libera solo con el token propio, vence solo (TTL) y es fail-open cuando Redis no
responde. Se omiten si falta TEST_REDIS_URL. Usan claves únicas por test y no vacían la
base: apuntar a una base lógica descartable (la 15 por defecto).

POO / SOLID
- L: la fixture anota el lock con el Protocol IdempotencyLock; mypy comprueba que
  RedisIdempotencyLock lo cumple.
- D: el adaptador recibe el cliente de Redis; el test arma uno con timeouts cortos.

NOTAS
"Un fake en memoria no prueba SET NX EX ni el script Lua de liberación, que es la parte
delicada: por eso estos tests van contra Redis real. Cada test usa una clave uuid4 para
no depender del estado que dejó otro".
Límite: el test de vencimiento espera ~1,2 s reales (TTL mínimo de Redis en segundos).

CÓMO CORRERLOS (desde services/payments-service, con docker compose up -d redis)
    make test-integration
"""

import asyncio
import os
from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from redis.asyncio import Redis

from src.domain.repositories import IdempotencyLock
from src.infrastructure.idempotency_lock import RedisIdempotencyLock

REDIS_URL = os.getenv("TEST_REDIS_URL")
pytestmark = pytest.mark.skipif(not REDIS_URL, reason="TEST_REDIS_URL not set")

KEY_PREFIX = "idempotency-lock:"


@pytest.fixture
async def client() -> AsyncIterator[Redis]:
    assert REDIS_URL
    redis_client = Redis.from_url(REDIS_URL, decode_responses=True, socket_timeout=1)
    yield redis_client
    await redis_client.aclose()


@pytest.fixture
def key() -> str:
    return f"test-{uuid4()}"


def lock_for(client: Redis, ttl_seconds: int = 30) -> IdempotencyLock:
    return RedisIdempotencyLock(client, ttl_seconds)


async def test_only_one_request_takes_the_lock(client: Redis, key: str) -> None:
    lock = lock_for(client)
    first = await lock.acquire(key)
    second = await lock.acquire(key)

    assert first is not None
    assert second is None
    await lock.release(key, first)


async def test_release_frees_the_lock_for_the_next_request(client: Redis, key: str) -> None:
    lock = lock_for(client)
    token = await lock.acquire(key)
    assert token is not None

    await lock.release(key, token)

    assert await client.get(KEY_PREFIX + key) is None
    assert await lock.acquire(key) is not None
    await client.delete(KEY_PREFIX + key)


async def test_release_with_a_foreign_token_does_not_delete_the_lock(
    client: Redis, key: str
) -> None:
    lock = lock_for(client)
    token = await lock.acquire(key)
    assert token is not None

    await lock.release(key, "someone-elses-token")

    assert await client.get(KEY_PREFIX + key) == token
    await lock.release(key, token)


async def test_lock_has_a_ttl_and_expires_by_itself(client: Redis, key: str) -> None:
    lock = lock_for(client, ttl_seconds=1)
    assert await lock.acquire(key) is not None
    assert 0 < await client.pttl(KEY_PREFIX + key) <= 1000

    await asyncio.sleep(1.2)

    assert await lock.acquire(key) is not None  # un proceso caído no la deja tomada
    await client.delete(KEY_PREFIX + key)


async def test_is_fail_open_when_redis_is_unreachable(key: str) -> None:
    # Puerto sin Redis: cada comando falla; el lock deja pasar y no lanza.
    broken = Redis.from_url(
        "redis://127.0.0.1:1/0", decode_responses=True, socket_connect_timeout=0.2
    )
    try:
        lock = RedisIdempotencyLock(broken, 30)
        token = await lock.acquire(key)
        assert token is not None
        await lock.release(key, token)  # tampoco lanza
    finally:
        await broken.aclose()
