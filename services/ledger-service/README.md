<!--
Guía de uso del ledger-service (entorno: documentación).

RESPONSABILIDAD
Explicar cómo configurar, migrar y probar el servicio. No describe la arquitectura completa:
eso vive en los encabezados de cada archivo y en docker-compose.yml.

POO/SOLID: no aplica.

LIMITACIONES
Cubre movimientos, configuración local, migraciones, tests y chequeo de tipos. Falta la sección de despliegue.

Entrevista: "cada servicio documenta cómo se prueba y qué infraestructura necesita".
-->

# ledger-service

Servicio contable (cuentas y saldos). FastAPI + SQLAlchemy async + PostgreSQL.

## Crédito y débito: `reference_id` obligatorio

`POST /accounts/{account_id}/credit` y `POST /accounts/{account_id}/debit` exigen `reference_id` (UUID) en el body. Si falta (o es `null`), la respuesta es `422` y no se mueve el saldo. Cada movimiento nuevo lleva su propio `reference_id`:

```bash
ACCOUNT=$(curl -s -X POST localhost:8000/accounts -H 'Content-Type: application/json' -d '{"currency":"USD"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')

curl -s -X POST localhost:8000/accounts/$ACCOUNT/credit -H 'Content-Type: application/json' \
  -d "{\"amount\":\"100.00\",\"currency\":\"USD\",\"reference_id\":\"$(python3 -c 'import uuid;print(uuid.uuid4())')\"}"
```

| Situación | Resultado |
|---|---|
| `reference_id` nuevo | Se aplica el movimiento y se graba una fila en `ledger_operations` (misma transacción que el saldo): `200` |
| Mismo `reference_id`, misma cuenta, tipo, monto y moneda (reintento) | Devuelve la cuenta sin repetir el movimiento: `200` |
| Mismo `reference_id` con otros datos | `409` (`IdempotencyConflictError`) |
| Falta `reference_id` | `422` |

Como todo movimiento aprobado deja su fila, para una cuenta creada con este contrato la suma de `CREDIT` menos la de `DEBIT` en `ledger_operations` es exactamente `accounts.balance` (lo verifica un test de integración). Las cuentas con movimientos hechos antes de volver obligatorio el campo no tienen el historial completo: para ellas esa igualdad no se cumple.

## Configuración y migraciones

El servicio lee su configuración del entorno (`src/infrastructure/config.py`). `DATABASE_URL` es obligatoria: sin ella, el servicio y Alembic fallan al arrancar.

Para desarrollo local, creá tu `.env` a partir de la plantilla (desde `services/ledger-service/`):

```bash
cp .env.example .env
```

- `.env.example` se versiona (sin secretos reales); `.env` está en `.gitignore`.
- El `.env` apunta a la base `ledger` (desarrollo). Una variable de entorno real tiene prioridad sobre el `.env`.
- En producción/CI no hay `.env`: las variables las inyecta la plataforma (en `docker-compose.yml` se definen en `environment`).

Migrar la base de desarrollo (`ledger`, toma `DATABASE_URL` del `.env`):

```bash
make migrate        # equivale a: uv run alembic upgrade head
```

La base de test (`ledger_test`) usa su propia URL (`TEST_DATABASE_URL`, definida en el `Makefile`) y se migra sola al correr los tests de integración (`tests/integration/conftest.py`); `make migrate-test` la migra sin correr tests. Nunca cambies el `.env` para apuntar a `ledger_test`: un comando olvidado migraría la base equivocada.

## Tests

| Comando | Qué corre | Necesita Postgres |
|---|---|---|
| `uv run pytest` | Unitarios. Los de integración se omiten si falta `TEST_DATABASE_URL` | No |
| `make test-unit` | Solo `tests/unit` | No |
| `make test-integration` | Solo `tests/integration` (API contra `ledger_test` real), con `TEST_DATABASE_URL` | Sí |
| `make test-all` | `test-unit` + `test-integration` | Sí |
| `make run` | Arranca la API en `:8000` con recarga (no a la vez que el ledger de docker compose, que usa el mismo puerto) | Sí (`ledger-db` migrada y `.env`) |
| `make migrate` / `make migrate-test` | Migra `ledger` (vía `.env`) / `ledger_test` sin correr tests (opcional: los tests ya la migran) | Sí |
| `make typecheck` | `mypy --strict` sobre `src` y `tests` (config en `pyproject.toml`) | No |

Ejecutá estos comandos desde `services/ledger-service/`. `make test-integration` equivale a:

```bash
TEST_DATABASE_URL=postgresql+asyncpg://ledger:ledger_dev_password@127.0.0.1:5433/ledger_test uv run pytest tests/integration -v
```

Para usar otra base: `make test-all TEST_DATABASE_URL=postgresql+asyncpg://...`.

### Preparación para `make test-all`

`make` no levanta Postgres por vos:

```bash
# Desde la raíz del repo: levantar Postgres (crea ledger y ledger_test al inicializar el volumen).
docker compose up -d ledger-db
```

Las tablas de `ledger_test` las crea la propia suite: `tests/integration/conftest.py` corre `alembic upgrade head` sobre `TEST_DATABASE_URL` antes del primer test de integración.

`docker-compose.yml` crea `ledger_test` con el script `db/init-databases.sql`, que Postgres solo ejecuta con el volumen vacío. Si el volumen ya existía sin ella: `docker compose exec ledger-db createdb -U ledger ledger_test`.

Los tests de integración insertan filas: usá siempre una base descartable, nunca `ledger`.

### Requisito: GNU make

En Ubuntu/WSL: `sudo apt install make`.
