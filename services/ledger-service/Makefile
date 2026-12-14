# Atajos de desarrollo del ledger-service (entorno: automatización de comandos).
#
# RESPONSABILIDAD
# Dar nombres cortos a los comandos de test, migración de la base de test y chequeo
# de tipos, para no escribir a mano la cadena de TEST_DATABASE_URL. No contiene lógica de negocio ni modifica
# los tests.
#
# POO/SOLID: no aplica POO. S: cada target hace una sola cosa (test-unit no toca la
# base; test-all la usa; migrate-test solo migra ledger_test; typecheck solo analiza el código, sin ejecutarlo).
#
# LIMITACIONES
# - Ningún target levanta Postgres ni crea bases: se asume docker compose up -d
#   ledger-db (que crea ledger y ledger_test al inicializar el volumen).
# - test-all no necesita migrate-test: tests/integration/conftest.py migra ledger_test
#   antes del primer test. migrate-test sirve para migrarla sin correr tests.
# - Requiere GNU make instalado (en Ubuntu/WSL: sudo apt install make).
#
# Entrevista: "pytest a secas corre solo lo unitario porque los de integración se
# omiten sin TEST_DATABASE_URL; el Makefile fija esa URL en un único lugar y evita
# errores de tipeo".

# ?= permite sobrescribirla: make test-all TEST_DATABASE_URL=postgresql+asyncpg://...
# El valor por defecto apunta a la base descartable (ledger_test), nunca a "ledger",
# porque los tests de integración insertan filas.
TEST_DATABASE_URL ?= postgresql+asyncpg://ledger:ledger_dev_password@127.0.0.1:5433/ledger_test

# Son nombres de tarea, no archivos: sin esto, un archivo llamado "test-all" haría
# que make considere el target como ya construido.
.PHONY: test-unit test-all migrate-test typecheck

# Se limita a tests/unit para que sea unitario aunque tengas TEST_DATABASE_URL
# exportada en tu shell (si no, pytest correría también los de integración).
test-unit:
	uv run pytest tests/unit -v

# La variable se pasa solo a este proceso, igual que al escribirla delante del
# comando en la terminal; no queda definida en tu shell.
test-all:
	TEST_DATABASE_URL=$(TEST_DATABASE_URL) uv run pytest -v

# Migra la base de test pasando la URL por entorno, sin tocar el .env: así un comando
# olvidado no migra la base equivocada.
migrate-test:
	DATABASE_URL=$(TEST_DATABASE_URL) uv run alembic upgrade head

# Análisis estático con mypy (config en [tool.mypy] de pyproject.toml). Es lo que
# verifica que los repositorios cumplan los Protocol: Python no lo comprueba al
# ejecutar. No necesita Postgres.
typecheck:
	uv run mypy
