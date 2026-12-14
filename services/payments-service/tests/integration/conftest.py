"""Preparación compartida de los tests de integración: migrar la base de test.

RESPONSABILIDAD (tests de integración)
Antes del primer test de esta carpeta, llevar la base de TEST_DATABASE_URL
(payments_test) a la última migración con `alembic upgrade head`. Así nadie tiene que
acordarse de migrar a mano, y una migración nueva se aplica sola en la próxima corrida.
Si TEST_DATABASE_URL no está definida no hace nada (los tests se omiten igual).

POO/SOLID: no aplica POO. S: la fixture solo migra; crear la base es tarea del script
db/init-databases.sql y limpiar datos, de cada archivo de test.

LIMITACIONES
- No crea la base: tiene que existir (la crea docker compose al inicializar el volumen).
- Solo avanza migraciones: no hace downgrade ni borra tablas o filas existentes.

EN LA ENTREVISTA
"La suite prepara su propio esquema con las mismas migraciones que producción: si una
migración se rompe, fallan los tests, y local y CI se preparan igual".
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

# Raíz del servicio (donde está alembic.ini): tests/integration/conftest.py -> ../../
SERVICE_ROOT = Path(__file__).resolve().parents[2]


# scope="session": migra una sola vez por corrida, no antes de cada test.
# autouse: aplica a todos los tests de esta carpeta sin pedirla explícitamente.
@pytest.fixture(scope="session", autouse=True)
def migrated_test_database() -> None:
    test_database_url = os.getenv("TEST_DATABASE_URL")
    if not test_database_url:
        return
    # Subproceso en vez de alembic.command en el mismo proceso: env.py llama a
    # asyncio.run() (choca con el loop de pytest-asyncio) y lee get_settings(), que
    # está en lru_cache. DATABASE_URL se pasa solo a este proceso, sin tocar el .env.
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=SERVICE_ROOT,
        env={**os.environ, "DATABASE_URL": test_database_url},
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        pytest.fail(f"alembic upgrade head failed on TEST_DATABASE_URL:\n{result.stderr}")
