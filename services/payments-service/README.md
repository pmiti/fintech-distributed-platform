<!--
Guía de uso del payments-service (entorno: documentación).

RESPONSABILIDAD
Explicar cómo configurar, migrar y probar el servicio. La arquitectura vive en los
encabezados de cada archivo y en docker-compose.yml.

POO/SOLID: no aplica.

LIMITACIONES
Cubre configuración local, migraciones, tests y chequeo de tipos. Aún no hay API HTTP,
cliente del ledger (HttpLedgerGateway) ni contenedor del servicio: llegan en el
Paso 2B.2. Falta la sección de despliegue.

Entrevista: "cada servicio documenta cómo se prueba y qué infraestructura necesita".
-->

# payments-service

Orquestador de pagos entre cuentas del ledger (saga con compensación). Hoy: dominio,
casos de uso y persistencia en PostgreSQL (SQLAlchemy async + Alembic).

## Configuración y migraciones

El servicio lee su configuración del entorno (`src/config.py`). `DATABASE_URL` es obligatoria: sin ella, el servicio y Alembic fallan al arrancar.

Para desarrollo local, levantá la base y creá tu `.env` a partir de la plantilla (la base desde la raíz del repo; el resto desde `services/payments-service/`):

```bash
docker compose up -d payments-db
cp .env.example .env
```

- `.env.example` se versiona (sin secretos reales); `.env` está en `.gitignore`.
- El `.env` apunta a la base `payments` (desarrollo, puerto `5434`). Una variable de entorno real tiene prioridad sobre el `.env`.
- `LEDGER_SERVICE_URL`, `LEDGER_TIMEOUT_SECONDS` y `LOG_LEVEL` tienen valor por defecto; se definen solo para cambiarlos (el ledger se usa desde el Paso 2B.2).
- En producción/CI no hay `.env`: las variables las inyecta la plataforma.

Migrar la base de desarrollo (`payments`, toma `DATABASE_URL` del `.env`):

```bash
make migrate        # equivale a: uv run alembic upgrade head
```

La base de test (`payments_test`) usa su propia URL (`TEST_DATABASE_URL`, definida en el `Makefile`) y se migra con `make migrate-test`. Nunca cambies el `.env` para apuntar a `payments_test`: un comando olvidado migraría la base equivocada.

`docker-compose.yml` crea `payments` y `payments_test` al inicializar el volumen de `payments-db` (script `db/init-databases.sql`). Si el volumen ya existía sin ella: `docker compose exec payments-db createdb -U payments payments_test`.

## Tests

| Comando | Qué corre | Necesita Postgres |
|---|---|---|
| `uv run pytest` | Unitarios. Los de integración se omiten si falta `TEST_DATABASE_URL` | No |
| `make test-unit` | Solo `tests/unit` | No |
| `make test-integration` | Solo `tests/integration`, con `TEST_DATABASE_URL` → `payments_test` | Sí |
| `make test-all` | `test-unit` + `test-integration` | Sí |
| `make migrate` / `make migrate-test` | Migra `payments` (vía `.env`) / `payments_test` | Sí |
| `make typecheck` | `mypy --strict` sobre `src` y `tests` (config en `pyproject.toml`) | No |

Ejecutá estos comandos desde `services/payments-service/`. Primera vez para `make test-all`:

```bash
docker compose up -d payments-db   # desde la raíz del repo
make migrate-test
make test-all
```

`make` no levanta Postgres ni migra por vos. Los tests de integración vacían (`TRUNCATE`) e insertan filas: usá siempre una base descartable, nunca `payments`. Para otra base: `make test-all TEST_DATABASE_URL=postgresql+asyncpg://...`.

### Requisito: GNU make

En Ubuntu/WSL: `sudo apt install make`.
