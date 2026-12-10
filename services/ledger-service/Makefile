# Atajos de desarrollo del ledger-service (entorno: automatización de comandos).
#
# RESPONSABILIDAD
# Dar nombres cortos a los comandos de test y de chequeo de tipos, para no escribir
# a mano la cadena de TEST_DATABASE_URL. No contiene lógica de negocio ni modifica
# los tests.
#
# POO/SOLID: no aplica POO. S: cada target hace una sola cosa (test-unit no toca la
# base; test-all la usa; typecheck solo analiza el código, sin ejecutarlo).
#
# LIMITACIONES
# - test-all NO levanta Postgres, ni crea la base ledger_test, ni migra: se asume que
#   ya lo hiciste (pasos en README.md, sección "Tests").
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
.PHONY: test-unit test-all typecheck

# Se limita a tests/unit para que sea unitario aunque tengas TEST_DATABASE_URL
# exportada en tu shell (si no, pytest correría también los de integración).
test-unit:
	uv run pytest tests/unit -v

# La variable se pasa solo a este proceso, igual que al escribirla delante del
# comando en la terminal; no queda definida en tu shell.
test-all:
	TEST_DATABASE_URL=$(TEST_DATABASE_URL) uv run pytest -v

# Análisis estático con mypy (config en [tool.mypy] de pyproject.toml). Es lo que
# verifica que los repositorios cumplan los Protocol: Python no lo comprueba al
# ejecutar. No necesita Postgres.
typecheck:
	uv run mypy
