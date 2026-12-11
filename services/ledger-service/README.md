<!--
Guía de uso del ledger-service (entorno: documentación).

RESPONSABILIDAD
Explicar cómo configurar, migrar y probar el servicio. No describe la arquitectura completa:
eso vive en los encabezados de cada archivo y en docker-compose.yml.

POO/SOLID: no aplica.

LIMITACIONES
Cubre configuración local, migraciones, tests y chequeo de tipos. Falta la sección de despliegue.

Entrevista: "cada servicio documenta cómo se prueba y qué infraestructura necesita".
-->

# ledger-service

Servicio contable (cuentas y saldos). FastAPI + SQLAlchemy async + PostgreSQL.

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
uv run alembic upgrade head
```

Migrar la base de test: pasá la URL en la línea de comandos (ver "Preparación para `make test-all`"). Nunca cambies el `.env` para apuntar a `ledger_test`: un comando olvidado migraría la base equivocada.

## Tests

| Comando | Qué corre | Necesita Postgres |
|---|---|---|
| `uv run pytest` | Unitarios. Los de integración se omiten si falta `TEST_DATABASE_URL` | No |
| `make test-unit` | Solo `tests/unit` | No |
| `make test-all` | Unitarios + integración (`pytest -v` con `TEST_DATABASE_URL` ya definida) | Sí |
| `make typecheck` | `mypy --strict` sobre `src` y `tests` (config en `pyproject.toml`) | No |

Ejecutá estos comandos desde `services/ledger-service/`. `make test-all` equivale a:

```bash
TEST_DATABASE_URL=postgresql+asyncpg://ledger:ledger_dev_password@127.0.0.1:5433/ledger_test uv run pytest -v
```

Para usar otra base: `make test-all TEST_DATABASE_URL=postgresql+asyncpg://...`.

### Preparación para `make test-all`

`make` no hace estos pasos por vos. Hacelos una vez:

```bash
# Desde la raíz del repo: levantar Postgres y crear la base descartable.
docker compose up -d ledger-db
docker compose exec ledger-db createdb -U ledger ledger_test

# Desde services/ledger-service: crear las tablas en esa base.
DATABASE_URL=postgresql+asyncpg://ledger:ledger_dev_password@127.0.0.1:5433/ledger_test uv run alembic upgrade head
```

Los tests de integración insertan filas: usá siempre una base descartable, nunca `ledger`.

### Requisito: GNU make

En Ubuntu/WSL: `sudo apt install make`.
