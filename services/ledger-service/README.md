<!--
Guía de uso del ledger-service (entorno: documentación).

RESPONSABILIDAD
Explicar cómo correr los tests y el chequeo de tipos del servicio. No describe la arquitectura completa:
eso vive en los encabezados de cada archivo y en docker-compose.yml.

POO/SOLID: no aplica.

LIMITACIONES
Solo cubre tests y chequeo de tipos. Faltan secciones de configuración y despliegue.

Entrevista: "cada servicio documenta cómo se prueba y qué infraestructura necesita".
-->

# ledger-service

Servicio contable (cuentas y saldos). FastAPI + SQLAlchemy async + PostgreSQL.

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
