<!--
Guía de uso del payments-service (entorno: documentación).

RESPONSABILIDAD
Explicar cómo configurar, migrar y probar el servicio. La arquitectura vive en los
encabezados de cada archivo y en docker-compose.yml.

POO/SOLID: no aplica.

LIMITACIONES
Cubre endpoints, configuración local, migraciones, ejecución, tests y chequeo de tipos.
Falta la sección de despliegue. Redis se usa como lock de request en curso y como broker
de Celery; ver "Limitaciones conocidas".

Notas: "cada servicio documenta cómo se prueba y qué infraestructura necesita".
-->

# payments-service

Orquestador de pagos entre cuentas del ledger (saga con compensación). FastAPI +
SQLAlchemy async + PostgreSQL, un cliente HTTP (`httpx`) hacia `ledger-service` y
Celery (worker y beat, con Redis como broker) para recuperar pagos huérfanos.

## Endpoints

Puerto `8002` en el host (`http://127.0.0.1:8002/docs` para la documentación interactiva).

| Método y ruta | Descripción | Respuestas |
|---|---|---|
| `POST /api/v1/payments` | Crea un pago y ejecuta la saga. Header obligatorio `Idempotency-Key` (1–255 caracteres) | `201` pago nuevo (aunque quede `FAILED`, `COMPENSATED` o `COMPENSATION_FAILED`: la orden existe, el resultado está en `status`); `200` reintento idempotente (mismos datos, sin tocar el ledger); `409` misma clave con datos distintos; `422` entrada inválida o clave ausente/vacía |
| `GET /api/v1/payments/{payment_id}` | Consulta un pago | `200`; `404` no existe; `422` id mal formado |
| `GET /health` | Estado del servicio y de `payments-db` (no consulta al ledger) | `200`; `503` si la base no responde |

Body de `POST /api/v1/payments`: `source_account_id` y `destination_account_id` (UUID), `amount` (string con hasta 2 decimales, p. ej. `"30.00"`) y `currency` (por defecto `USD`). Los montos viajan siempre como string.

Cada request acepta `X-Correlation-ID` (si falta se genera uno) y lo devuelve en la respuesta; el servicio lo reenvía al ledger, así que se puede seguir un pago en los logs JSON de ambos servicios.

Cómo se llama al ledger: `POST /accounts/{id}/debit` y `POST /accounts/{id}/credit`, con `reference_id` determinístico por paso (`uuid5(payment.id, "debit" | "credit" | "compensate")`). Así el ledger no repite un movimiento si se reintenta el paso, y el débito y la compensación nunca colisionan.

## Configuración y migraciones

El servicio lee su configuración del entorno (`src/infrastructure/config.py`). `DATABASE_URL` es obligatoria: sin ella, el servicio y Alembic fallan al arrancar.

Para desarrollo local, levantá la base y creá tu `.env` a partir de la plantilla (la base desde la raíz del repo; el resto desde `services/payments-service/`):

```bash
docker compose up -d payments-db
cp .env.example .env
```

- `.env.example` se versiona (sin secretos reales); `.env` está en `.gitignore`.
- El `.env` apunta a la base `payments` (desarrollo, puerto `5434`). Una variable de entorno real tiene prioridad sobre el `.env`.
- `LEDGER_SERVICE_URL` (en el `.env.example`: `http://127.0.0.1:8000`, el ledger publicado por compose) es la URL del ledger. `REDIS_URL` (opcional; en el `.env.example`: `redis://127.0.0.1:6379/0`, el Redis de compose) activa el lock de request en curso, con `REDIS_TIMEOUT_SECONDS` (0.5) e `IDEMPOTENCY_LOCK_TTL_SECONDS` (60, debe superar lo máximo que tarda una saga), `LEDGER_TIMEOUT_SECONDS` (5.0), la política de reintentos hacia el ledger (`LEDGER_RETRY_MAX_ATTEMPTS` = 3 intentos en total, `1` los desactiva; `LEDGER_RETRY_BASE_DELAY_SECONDS` = 0.2 y `LEDGER_RETRY_MAX_DELAY_SECONDS` = 2.0 para el backoff), `LOG_LEVEL` (`INFO`) y `SERVICE_NAME` tienen valor por defecto; se definen solo para cambiarlos.
- `CELERY_BROKER_URL` (en el `.env.example`: `redis://127.0.0.1:6379/1`) la necesitan solo el worker y beat. La recuperación periódica se ajusta con `RECOVERY_INTERVAL_SECONDS` (60), `RECOVERY_OLDER_THAN_MINUTES` (5, debe superar lo que tarda una saga) y `RECOVERY_BATCH_SIZE` (100).
- En producción/CI no hay `.env`: las variables las inyecta la plataforma.

Migrar la base de desarrollo (`payments`, toma `DATABASE_URL` del `.env`):

```bash
make migrate        # equivale a: uv run alembic upgrade head
```

La base de test (`payments_test`) usa su propia URL (`TEST_DATABASE_URL`, definida en el `Makefile`) y se migra sola al correr los tests de integración (`tests/integration/conftest.py`); `make migrate-test` la migra sin correr tests. Nunca cambies el `.env` para apuntar a `payments_test`: un comando olvidado migraría la base equivocada.

`docker-compose.yml` crea `payments` y `payments_test` al inicializar el volumen de `payments-db` (script `db/init-databases.sql`). Si el volumen ya existía sin ella: `docker compose exec payments-db createdb -U payments payments_test`.

## Ejecutar

Con Docker (desde la raíz del repo; levanta ambas bases, el ledger y los pagos, y migra solo):

```bash
docker compose up -d --build
```

Local, con recarga automática (desde `services/payments-service/`; necesita `.env`, `payments-db` migrada y el ledger arriba en `LEDGER_SERVICE_URL`):

```bash
make run    # http://127.0.0.1:8002/docs
```

### Recuperación periódica

`docker compose up` ya levanta `payments-worker` (ejecuta) y `payments-beat` (programa, una sola réplica). En local, con `redis` arriba: `make worker` y `make beat` en dos terminales. Cada corrida reanuda los `PENDING` viejos y lo registra en el log (`Recovery finished: found=… resumed=… skipped=… errors=…`):

```bash
docker compose logs -f payments-worker payments-beat
```

Antes de reanudar un pago toma el mismo lock por `Idempotency-Key` que usa la API; si otro request o corrida lo tiene, lo saltea.

### Probar el flujo completo

Con `docker compose up -d --build` hecho, desde cualquier carpeta. Crea dos cuentas en el ledger, fondea la primera (el ledger exige un `reference_id` único por movimiento) y paga 30.00:

```bash
A=$(curl -s -X POST localhost:8000/accounts -H 'Content-Type: application/json' -d '{"currency":"USD"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')
B=$(curl -s -X POST localhost:8000/accounts -H 'Content-Type: application/json' -d '{"currency":"USD"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')
curl -s -X POST localhost:8000/accounts/$A/credit -H 'Content-Type: application/json' \
  -d "{\"amount\":\"100.00\",\"currency\":\"USD\",\"reference_id\":\"$(python3 -c 'import uuid;print(uuid.uuid4())')\"}"

curl -i -X POST localhost:8002/api/v1/payments \
  -H 'Content-Type: application/json' -H 'Idempotency-Key: demo-1' -H 'X-Correlation-ID: demo-trace' \
  -d "{\"source_account_id\":\"$A\",\"destination_account_id\":\"$B\",\"amount\":\"30.00\"}"
```

Resultado esperado: `201` con `"status":"COMPLETED"`. Repetir el mismo `curl` devuelve `200` y el mismo pago, sin mover dinero otra vez. `curl localhost:8000/accounts/$A` muestra saldo `70.00` y la cuenta `$B`, `30.00`. Un monto mayor al saldo da `201` con `"status":"FAILED"` (el ledger rechazó el débito). Para ver la traza: `docker compose logs ledger-service payments-service | grep demo-trace`.

## Eventos de pago

Cuando un pago llega a su estado final (al crearlo o al recuperarlo) se emite `PaymentCompleted`, `PaymentFailed`, `PaymentCompensated` o `PaymentCompensationFailed`, con el formato de [`contracts/payment-events/v1.json`](../../contracts/payment-events/v1.json). Todavía no hay cola: el evento solo se escribe en el log (`Payment event: {...}`).

## Limitaciones conocidas

- Los eventos se publican después del commit, sin outbox: si el proceso cae entre ambos, o si publicar falla, el evento se pierde (el fallo queda en el log).

- El `PENDING` se confirma en su propia transacción antes de llamar al ledger y la conexión no se retiene durante el HTTP. Si el proceso cae a mitad de la saga, el pago queda `PENDING` (y, tras el débito, con el dinero ya movido); Celery Beat lo reanuda (o `make recover` a mano) cuando supera el umbral de antigüedad.
- Entre el débito y el guardado del estado final, el pago figura `PENDING` aunque el dinero ya se haya movido.
- El lock por pago de la recuperación es best-effort: sin Redis, o si vence antes de terminar la saga, dos procesos pueden reanudar el mismo pago (el ledger no duplica dinero). No hay alertas si una corrida tiene errores, solo el log. La consulta de `PENDING` viejos no tiene índice sobre `(status, created_at)`.
- Los fallos transitorios del ledger (timeout, error de red, 5xx) se reintentan con backoff exponencial y jitter, con el mismo `reference_id`; los 4xx no. Si se agotan los intentos el paso cuenta como fallo: un débito que el ledger sí aplicó pero no respondió deja el pago `FAILED` (el reintento reduce esa ventana, no la elimina). No hay circuit breaker, y con ledger caído un request puede tardar más de 15 s (3 intentos de hasta 5 s).
- Con Redis, un request con la misma `Idempotency-Key` que otro todavía en proceso recibe `409` ("in progress"; el cliente puede reintentar). Es una mejora de la respuesta, no la garantía: sin Redis, o si el lock venció, dos requests simultáneos se resuelven con el `UNIQUE` de la base: uno crea el pago y los demás reciben `200` (o `409` si los datos difieren). Nunca `500`. Con Redis caído el lock deja pasar (fail-open), pero cada request espera hasta `REDIS_TIMEOUT_SECONDS`.
- El ledger responde en `/accounts/...` (sin `/api/v1`); payments sí usa `/api/v1/payments`.

## Tests

| Comando | Qué corre | Necesita Postgres |
|---|---|---|
| `uv run pytest` | Unitarios. Los de integración se omiten si falta `TEST_DATABASE_URL` | No |
| `make test-unit` | Solo `tests/unit` | No |
| `make test-integration` | Solo `tests/integration` (repositorio y API contra `payments_test` real; el cliente del ledger contra un `httpx.MockTransport`; el lock contra Redis real, base 15), con `TEST_DATABASE_URL` y `TEST_REDIS_URL` | Sí (`payments-db` y `redis`) |
| `make run` | Arranca la API en `:8002` con recarga | Sí (`payments-db`) |
| `make recover` | Reanuda una vez los pagos `PENDING` huérfanos (por defecto: más viejos que 5 min, lote de 100). Para otros valores: `uv run python -m src.recover_pending --older-than-minutes 10 --limit 50`. Sale con código 1 si algún pago falló de forma inesperada | Sí (`payments-db` y ledger) |
| `make test-all` | `test-unit` + `test-integration` | Sí |
| `make migrate` / `make migrate-test` | Migra `payments` (vía `.env`) / `payments_test` sin correr tests (opcional: los tests ya la migran) | Sí |
| `make worker` / `make beat` | Ejecutan y programan la recuperación periódica | Sí (`payments-db`, `redis` y ledger) |
| `make typecheck` | `mypy --strict` sobre `src` y `tests` (config en `pyproject.toml`) | No |

Ejecutá estos comandos desde `services/payments-service/`. Primera vez para `make test-all`:

```bash
docker compose up -d payments-db   # desde la raíz del repo
make test-all
```

`make` no levanta Postgres por vos. Las tablas de `payments_test` las crea la propia suite: `tests/integration/conftest.py` corre `alembic upgrade head` sobre `TEST_DATABASE_URL` antes del primer test de integración. Los tests de integración vacían (`TRUNCATE`) e insertan filas: usá siempre una base descartable, nunca `payments`. Para otra base: `make test-all TEST_DATABASE_URL=postgresql+asyncpg://...`.

### Requisito: GNU make

En Ubuntu/WSL: `sudo apt install make`.
