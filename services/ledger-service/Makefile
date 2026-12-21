# Atajos de desarrollo del ledger-service (entorno: automatización de comandos).
#
# RESPONSABILIDAD
# Dar nombres cortos a los comandos de test, migración, ejecución local y chequeo de
# tipos, para no escribir a mano las URLs de las bases. No contiene lógica de negocio
# ni modifica los tests.
#
# POO/SOLID: no aplica POO. S: cada target hace una sola cosa (test-unit no toca la
# base; test-integration la usa; test-all encadena ambos; migrate solo migra; run solo
# arranca la API; typecheck solo analiza el código, sin ejecutarlo).
#
# LIMITACIONES
# - Ningún target levanta Postgres ni crea bases: se asume docker compose up -d
#   ledger-db (que crea ledger y ledger_test al inicializar el volumen).
# - test-integration no necesita migrate-test: tests/integration/conftest.py migra
#   ledger_test antes del primer test. migrate-test sirve para migrarla sin correr
#   tests. make migrate migra solo la base de desarrollo.
# - run necesita ledger-db migrada (make migrate) y un .env (ver README). Usa el
#   puerto 8000, el mismo que publica docker compose: no corras ambos a la vez.
# - lint no modifica archivos (ruff check + ruff format --check, igual que la CI);
#   format sí los reescribe. Config en [tool.ruff] de pyproject.toml.
# - Requiere GNU make instalado (en Ubuntu/WSL: sudo apt install make).
#
# Entrevista: "los mismos nombres de target en todos los servicios: quien conoce uno,
# conoce los demás; la URL de la base de test se fija en un único lugar".

# ?= permite sobrescribirla: make test-all TEST_DATABASE_URL=postgresql+asyncpg://...
# El valor por defecto apunta a la base descartable (ledger_test), nunca a "ledger",
# porque los tests de integración insertan filas.
TEST_DATABASE_URL ?= postgresql+asyncpg://ledger:ledger_dev_password@127.0.0.1:5433/ledger_test

# Son nombres de tarea, no archivos: sin esto, un archivo llamado "test-all" haría
# que make considere el target como ya construido.
.PHONY: test-unit test-integration test-all migrate migrate-test run typecheck lint format

# Se limita a tests/unit para que sea unitario aunque tengas TEST_DATABASE_URL
# exportada en tu shell (si no, pytest correría también los de integración).
test-unit:
	uv run pytest tests/unit -v

# La variable se pasa solo a este proceso, igual que al escribirla delante del
# comando en la terminal; no queda definida en tu shell.
test-integration:
	TEST_DATABASE_URL=$(TEST_DATABASE_URL) uv run pytest tests/integration -v

# Encadena ambos: si falla un unitario, make se detiene antes de tocar la base.
test-all: test-unit test-integration

# Migra la base de desarrollo: DATABASE_URL sale del .env (ver README).
migrate:
	uv run alembic upgrade head

# Migra la base de test pasando la URL por entorno, sin tocar el .env: así un comando
# olvidado no migra la base equivocada.
migrate-test:
	DATABASE_URL=$(TEST_DATABASE_URL) uv run alembic upgrade head

# --factory: uvicorn llama a create_app() para construir la app, así importar el módulo
# no exige variables de entorno (igual que el Dockerfile). --reload reinicia el
# servidor al guardar cambios: solo para desarrollo.
run:
	uv run uvicorn --factory src.api.main:create_app --reload --port 8000

# Análisis estático con mypy (config en [tool.mypy] de pyproject.toml). Es lo que
# verifica que los repositorios cumplan los Protocol: Python no lo comprueba al
# ejecutar. No necesita Postgres.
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
