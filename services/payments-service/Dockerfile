# Imagen de payments-service (entorno: empaquetado).
# Responsabilidad: construir la imagen de ejecución del servicio.
# POO/SOLID: no aplica POO. S por etapa: builder instala y runtime ejecuta.
# Entrevista: "multi-stage y usuario no-root: imagen sin uv, tests ni
# dependencias de desarrollo, y con menos privilegios".

# --- Etapa de build: instala las dependencias de producción bloqueadas ---------
FROM python:3.12-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app
# Se copian primero los manifiestos: la capa de dependencias queda en caché mientras
# no cambien. --locked falla si uv.lock está desactualizado.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

# --- Etapa runtime: solo .venv y código, con usuario no-root (uid 10001) ------
FROM python:3.12-slim AS runtime

RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home app

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
# Los archivos son de root: el usuario de la aplicación no puede modificarlos.
COPY --from=builder /app/.venv ./.venv
COPY alembic.ini ./
COPY alembic ./alembic
COPY src ./src

USER app
EXPOSE 8000

# Sin access logs de uvicorn: el middleware ya registra cada request en JSON.
# En forma exec (lista JSON), uvicorn es PID 1 y recibe las señales de parada.
CMD ["uvicorn", "--factory", "src.api.main:create_app", \
     "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
