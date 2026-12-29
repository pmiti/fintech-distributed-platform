# Atajos de desarrollo del payments-service (entorno: automatización de comandos).
#
# RESPONSABILIDAD
# Dar nombres cortos a los comandos de test, migración, ejecución local y chequeo de
# tipos, para no escribir a mano las URLs de las bases. No contiene lógica de negocio ni modifica los
# tests.
#
# POO/SOLID: no aplica POO. S: cada target hace una sola cosa (test-unit no toca la
# base; test-integration la usa; test-all encadena ambos; migrate solo migra; run solo
# arranca la API; recover corre la recuperación una vez; worker y beat la corren de
# forma periódica; typecheck solo analiza el código, sin ejecutarlo).
#
# LIMITACIONES
# - Ningún target levanta Postgres, Redis ni crea bases: se asume docker compose up -d
#   payments-db redis (que crea payments y payments_test al inicializar el volumen).
# - test-integration no necesita migrate-test: tests/integration/conftest.py migra
#   payments_test antes del primer test. migrate-test sirve para migrarla sin correr
#   tests. make migrate migra solo la base de desarrollo.
# - run necesita payments-db migrada (make migrate) y un .env (ver README). La
#   llamada al ledger-service solo funciona si éste está levantado (LEDGER_SERVICE_URL).
# - lint no modifica archivos (ruff check + ruff format --check, igual que la CI);
#   format sí los reescribe. Config en [tool.ruff] de pyproject.toml.
# - Requiere GNU make instalado (en Ubuntu/WSL: sudo apt install make).
#
# Notas: "los mismos nombres de target en todos los servicios: quien conoce uno,
# conoce los demás; la URL de la base de test se fija en un único lugar".

# ?= permite sobrescribirla: make test-all TEST_DATABASE_URL=postgresql+asyncpg://...
# El valor por defecto apunta a la base descartable (payments_test), nunca a
# "payments", porque los tests de integración borran e insertan filas.
TEST_DATABASE_URL ?= postgresql+asyncpg://payments:payments_dev_password@127.0.0.1:5434/payments_test

# Redis descartable de los tests del lock (base lógica 15; compose publica el 6379 y usa
# la 0 para los locks reales). Los tests usan claves únicas y no vacían la base.
TEST_REDIS_URL ?= redis://127.0.0.1:6379/15

# Son nombres de tarea, no archivos: sin esto, un archivo llamado "test-all" haría
# que make considere el target como ya construido.
.PHONY: test-unit test-integration test-all migrate migrate-test run recover worker beat typecheck lint format

# Se limita a tests/unit para que sea unitario aunque tengas TEST_DATABASE_URL
# exportada en tu shell.
test-unit:
	uv run pytest tests/unit -v

# La variable se pasa solo a este proceso; no queda definida en tu shell.
test-integration:
	TEST_DATABASE_URL=$(TEST_DATABASE_URL) TEST_REDIS_URL=$(TEST_REDIS_URL) uv run pytest tests/integration -v

test-all: test-unit test-integration

# Migra la base de desarrollo: DATABASE_URL sale del .env (ver README).
migrate:
	uv run alembic upgrade head

# Migra la base de test pasando la URL por entorno, sin tocar el .env: así un comando
# olvidado no migra la base equivocada.
migrate-test:
	DATABASE_URL=$(TEST_DATABASE_URL) uv run alembic upgrade head

# --factory: uvicorn llama a create_app() para construir la app, así importar el módulo
# no exige variables de entorno (igual que ledger-service y su Dockerfile). --reload
# reinicia el servidor al guardar cambios: solo para desarrollo. El puerto 8002 es el
# mismo que publica docker compose, para que no choque con el ledger (8000).
run:
	uv run uvicorn --factory src.api.main:create_app --reload --port 8002

# Reanuda una vez los pagos PENDING huérfanos (umbral y lote por defecto en el comando).
# Usa DATABASE_URL y LEDGER_SERVICE_URL del .env: necesita payments-db y el ledger arriba.
# Otros valores: uv run python -m src.recover_pending --older-than-minutes 10 --limit 50
recover:
	uv run python -m src.recover_pending

# Worker y beat locales (en dos terminales): usan CELERY_BROKER_URL, DATABASE_URL,
# REDIS_URL y LEDGER_SERVICE_URL del .env. Debe haber un solo beat.
worker:
	uv run celery -A src.worker:celery_app worker --concurrency=1

beat:
	uv run celery -A src.worker:celery_app beat --schedule /tmp/celerybeat-schedule

# Análisis estático con mypy (config en [tool.mypy] de pyproject.toml). Es lo que
# verifica que los fakes y repositorios cumplan los Protocol: Python no lo comprueba
# al ejecutar. No necesita base de datos.
typecheck:
	uv run mypy

# Es lo mismo que corre la CI: reglas de ruff y verificación del formato, sin escribir.
lint:
	uv run ruff check
	uv run ruff format --check

# Aplica los arreglos automáticos de ruff (imports ordenados, sintaxis moderna) y
# reformatea. Revisá el diff antes de commitear.
format:
	uv run ruff check --fix
	uv run ruff format
