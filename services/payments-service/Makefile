# Atajos de desarrollo del payments-service (entorno: automatización de comandos).
#
# RESPONSABILIDAD
# Dar nombres cortos a los comandos de test, migración y chequeo de tipos, para no
# escribir a mano las URLs de las bases. No contiene lógica de negocio ni modifica los
# tests.
#
# POO/SOLID: no aplica POO. S: cada target hace una sola cosa (test-unit no toca la
# base; test-integration la usa; test-all encadena ambos; migrate solo migra;
# typecheck solo analiza el código, sin ejecutarlo).
#
# LIMITACIONES
# - Ningún target levanta Postgres ni crea bases: se asume docker compose up -d
#   payments-db (que crea payments y payments_test al inicializar el volumen).
# - test-integration NO migra payments_test: corré make migrate-test antes (o la
#   primera vez que la crees). make migrate migra solo la base de desarrollo.
# - Requiere GNU make instalado (en Ubuntu/WSL: sudo apt install make).
#
# Entrevista: "los mismos nombres de target en todos los servicios: quien conoce uno,
# conoce los demás; la URL de la base de test se fija en un único lugar".

# ?= permite sobrescribirla: make test-all TEST_DATABASE_URL=postgresql+asyncpg://...
# El valor por defecto apunta a la base descartable (payments_test), nunca a
# "payments", porque los tests de integración borran e insertan filas.
TEST_DATABASE_URL ?= postgresql+asyncpg://payments:payments_dev_password@127.0.0.1:5434/payments_test

# Son nombres de tarea, no archivos: sin esto, un archivo llamado "test-all" haría
# que make considere el target como ya construido.
.PHONY: test-unit test-integration test-all migrate migrate-test typecheck

# Se limita a tests/unit para que sea unitario aunque tengas TEST_DATABASE_URL
# exportada en tu shell.
test-unit:
	uv run pytest tests/unit -v

# La variable se pasa solo a este proceso; no queda definida en tu shell.
test-integration:
	TEST_DATABASE_URL=$(TEST_DATABASE_URL) uv run pytest tests/integration -v

test-all: test-unit test-integration

# Migra la base de desarrollo: DATABASE_URL sale del .env (ver README).
migrate:
	uv run alembic upgrade head

# Migra la base de test pasando la URL por entorno, sin tocar el .env: así un comando
# olvidado no migra la base equivocada.
migrate-test:
	DATABASE_URL=$(TEST_DATABASE_URL) uv run alembic upgrade head

# Análisis estático con mypy (config en [tool.mypy] de pyproject.toml). Es lo que
# verifica que los fakes y repositorios cumplan los Protocol: Python no lo comprueba
# al ejecutar. No necesita base de datos.
typecheck:
	uv run mypy
