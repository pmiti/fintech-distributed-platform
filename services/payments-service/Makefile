# Atajos de desarrollo del payments-service (entorno: automatización de comandos).
#
# RESPONSABILIDAD
# Dar nombres cortos a los comandos de test y de chequeo de tipos. No contiene lógica
# de negocio ni modifica los tests.
#
# POO/SOLID: no aplica POO. S: cada target hace una sola cosa (test-unit corre los
# tests; typecheck solo analiza el código, sin ejecutarlo).
#
# LIMITACIONES
# - Etapa 1: no hay base de datos, así que no existe un target de integración
#   (test-all) todavía; se agregará cuando haya infraestructura real.
# - Requiere GNU make instalado (en Ubuntu/WSL: sudo apt install make).
#
# Entrevista: "los mismos nombres de target en todos los servicios: quien conoce uno,
# conoce los demás".

# Son nombres de tarea, no archivos: sin esto, un archivo llamado "typecheck" haría
# que make considere el target como ya construido.
.PHONY: test-unit typecheck

test-unit:
	uv run pytest tests/unit -v

# Análisis estático con mypy (config en [tool.mypy] de pyproject.toml). Es lo que
# verifica que los fakes y repositorios cumplan los Protocol: Python no lo comprueba
# al ejecutar. No necesita base de datos.
typecheck:
	uv run mypy
