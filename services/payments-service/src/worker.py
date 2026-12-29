"""Punto de entrada de Celery: celery -A src.worker worker | beat.

RESPONSABILIDAD (punto de entrada; composition root de worker y beat, fuera de la API)
Leer la configuración del entorno y construir la app de Celery que el comando `celery`
importa por nombre (celery_app). Está aparte de celery_app.py para que ese módulo se
pueda importar en tests sin variables de entorno.

POO/SOLID: no aplica POO. S: solo arranque. D: aquí se entrega Settings a la factory.

NOTAS
"Un mismo código e imagen para API, worker y beat: cambia solo el comando". Si falta
CELERY_BROKER_URL o DATABASE_URL, el proceso falla al arrancar (fail fast).
"""

from src.infrastructure.celery_app import create_celery_app, use_json_logging
from src.infrastructure.config import get_settings

settings = get_settings()
use_json_logging(settings)
celery_app = create_celery_app(settings)
