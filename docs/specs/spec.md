<!--
Plan de implementación activo del monorepo (entorno: documentación, metodología SDD).

RESPONSABILIDAD
Ser la única fuente del plan: qué está hecho, qué falta, en qué orden, con qué alcance
y qué tests deben pasar para cerrar cada etapa. El detalle técnico de lo ya hecho vive
en los encabezados de cada archivo, no aquí.

POO/SOLID: no aplica.

LIMITACIONES
- Los hitos [x] se verificaron el 2026-12-18 leyendo el código y corriendo los tests
  unitarios (ledger 42 y payments 79, todos pasan). Los tests de integración existen
  pero NO se corrieron en ese relevamiento porque Docker no estaba levantado.
- El orden de las etapas pendientes es una propuesta: se puede reordenar.

Entrevista: "trabajo por especificación: cada etapa tiene alcance, criterio de
aceptación (tests) y un checkpoint de revisión humana antes del commit".
-->

# Spec: fintech-distributed-platform

## Cómo usar este archivo

- Se trabaja **una etapa por vez**, en orden.
- Cada etapa termina con sus tests en verde y un **Checkpoint**: se frena, se reportan
  los cambios y se espera la revisión humana antes de `git add`, commit o avanzar.
- Tests (desde la carpeta del servicio):
  - **Unitarios**: `make test-unit` (o `uv run pytest`). Para `domain/` y `application/`.
  - **Integración**: `make test-all` (unit + integración contra la base descartable
    `*_test`). Para `infrastructure/`, `api/`, queries, migraciones, y llamadas entre
    servicios o colas. Requiere `docker compose up -d ledger-db payments-db`.
  - En toda etapa que toque código Python, además: `make typecheck` (mypy --strict).

## Hitos completados

### Base del monorepo
- [x] Estructura de monorepo con `uv`, Python 3.12, `CLAUDE.md` y README raíz.
- [x] `docker-compose.yml` con `ledger-db`, `payments-db`, `ledger-service` y
      `payments-service` (cada servicio con su propia base).

### ledger-service (puerto 8000)
- [x] Dominio: `Account` (entidad encapsulada), `Money` (VO frozen, `Decimal`),
      `LedgerOperation`, excepciones de dominio.
- [x] Aplicación: `AccountService` (crear, consultar, acreditar, debitar) con
      repositorios inyectados por `Protocol` (`AccountReader` / `AccountWriter`).
- [x] Infraestructura: repositorio PostgreSQL (`SELECT ... FOR UPDATE`) y en memoria.
- [x] Idempotencia de credit/debit con `reference_id` obligatorio y tabla
      `ledger_operations` en la misma transacción que el saldo.
- [x] API: endpoints REST, mapeo de errores de dominio a HTTP, health check con base.
- [x] Logs JSON y `X-Correlation-ID` (middleware ASGI + `ContextVar`).
- [x] Migraciones Alembic (`accounts`, `ledger_operations`) y base `ledger_test`
      creada al inicializar el volumen.
- [x] Tests unitarios y de integración (la integración migra la base sola).

### payments-service (puerto 8002)
- [x] Dominio: `Payment` con máquina de estados (PENDING, COMPLETED, FAILED,
      COMPENSATED, COMPENSATION_FAILED) y `Money`.
- [x] Aplicación: saga orquestada (débito, crédito, compensación) con `reference_id`
      determinístico por paso (`uuid5`) e idempotencia por `Idempotency-Key`.
- [x] Infraestructura: repositorio PostgreSQL (UNIQUE en la clave), gateway HTTP al
      ledger (`httpx`) que reenvía `X-Correlation-ID`, configuración 12-factor.
- [x] API, migración Alembic (`payments`) y base `payments_test`.
- [x] Tests unitarios y de integración (repositorio, gateway y API).

## Etapas pendientes

### Etapa 1 — ledger: `reference_id` reutilizado en otra cuenta responde 409
- [ ] Hoy, dos requests con el mismo `reference_id` sobre cuentas distintas chocan en el
      UNIQUE de `ledger_operations` y terminan en 500.
- **Alcance**: traducir ese `IntegrityError` a `IdempotencyConflictError` (409) sin
      efectos parciales. **Fuera**: cambiar el modelo de idempotencia.
- **Tests**: integración (`make test-all` en `ledger-service`), con un test que
      reproduzca el choque.
- **Checkpoint**: frenar y esperar revisión.

### Etapa 2 — payments: confirmar el pago PENDING antes de llamar al ledger
- [ ] Hoy toda la saga corre en una transacción: si el proceso cae a mitad, el
      rollback borra el PENDING y un débito ya hecho queda sin rastro local.
- **Alcance**: persistir el PENDING en su propia transacción (commit) y guardar el
      estado final en otra; no mantener la conexión abierta durante la llamada HTTP.
      **Fuera**: el job de recuperación (Etapa 3 y 4).
- **Tests**: integración (`make test-all` en `payments-service`); unitarios si cambia
      el caso de uso.
- **Checkpoint**: frenar y esperar revisión.

### Etapa 3 — payments: caso de uso de recuperación de pagos PENDING huérfanos
- [ ] Un caso de uso que toma pagos PENDING más viejos que un umbral y reanuda la
      saga reutilizando los `reference_id` determinísticos (el ledger no repite
      movimientos).
- **Alcance**: `application/` (y, si hace falta, un método nuevo en el `Protocol` del
      repositorio y en el repositorio en memoria). **Fuera**: cómo se dispara.
- **Tests**: unitarios (`make test-unit`) con fakes.
- **Checkpoint**: frenar y esperar revisión.

### Etapa 4 — payments: disparar la recuperación
- [ ] Implementar la consulta en PostgreSQL y exponer la recuperación como comando
      ejecutable (script/CLI). Más adelante se podrá programar con Celery beat.
- **Alcance**: `infrastructure/` (query de PENDING viejos) y punto de entrada.
- **Tests**: integración (`make test-all` en `payments-service`).
- **Checkpoint**: frenar y esperar revisión.

### Etapa 5 — Redis en el entorno y caché de idempotencia en payments
- [ ] Agregar `redis` a `docker-compose.yml` y un adaptador que responda rápido las
      repeticiones de `Idempotency-Key`. PostgreSQL (UNIQUE) sigue siendo la fuente
      de verdad; Redis es solo caché.
- **Alcance**: compose, configuración, adaptador en `infrastructure/` detrás de un
      `Protocol`. **Fuera**: usar Redis como broker (Etapa 7).
- **Tests**: unitarios para la lógica de caché con fake; integración contra Redis real.
- **Checkpoint**: frenar y esperar revisión.

### Etapa 6 — Puerto de eventos de auditoría
- [ ] Definir un `Protocol` `AuditPublisher` en el dominio y publicar eventos
      (p. ej. `PaymentCompleted`, `PaymentFailed`) desde los casos de uso, con una
      implementación en memoria.
- **Alcance**: `domain/` y `application/` de payments (ledger, si se decide).
      **Fuera**: broker real.
- **Tests**: unitarios (`make test-unit`).
- **Checkpoint**: frenar y esperar revisión.

### Etapa 7 — Publicador Celery (Redis como broker)
- [ ] Adaptador de `AuditPublisher` que encola tareas Celery en Redis, con el
      `correlation_id` dentro del evento.
- **Alcance**: `infrastructure/` y composition root. **Fuera**: el consumidor.
- **Tests**: integración (encolado contra Redis real).
- **Checkpoint**: frenar y esperar revisión.

### Etapa 8 — `audit-worker`: consumidor Celery que guarda en MongoDB
- [ ] Nuevo servicio `services/audit-worker/` con la misma estructura por capas,
      `Makefile` y README; servicio `mongo` en compose.
- **Alcance**: consumir eventos y persistirlos (Motor/PyMongo) de forma idempotente.
      **Fuera**: archivado en S3.
- **Tests**: unitarios del mapeo/evento; integración contra MongoDB de test.
- **Checkpoint**: frenar y esperar revisión.

### Etapa 9 — Archivado de auditoría en S3 (LocalStack)
- [ ] Exportar lotes de eventos a un bucket S3 emulado con LocalStack.
- **Alcance**: adaptador S3 detrás de un `Protocol`, servicio `localstack` en compose.
- **Tests**: integración contra LocalStack.
- **Checkpoint**: frenar y esperar revisión.

### Etapa 10 — Autenticación JWT
- [ ] Validar un JWT en los endpoints públicos de payments (y decidir cómo se
      autentica payments ante el ledger).
- **Alcance**: `api/` (dependencia de FastAPI) y configuración. **Fuera**: emisión de
      tokens / gestión de usuarios.
- **Tests**: unitarios de la validación del token; integración de los endpoints
      (401/403).
- **Checkpoint**: frenar y esperar revisión.

### Etapa 11 — Observabilidad: métricas
- [ ] Exponer `/metrics` (Prometheus) en ambos servicios: requests, errores, latencia.
- **Alcance**: middleware/endpoint en `api/`. **Fuera**: centralizar logs y tracing con
      OpenTelemetry (posibles etapas futuras).
- **Tests**: integración (el endpoint responde y cuenta requests).
- **Checkpoint**: frenar y esperar revisión.

### Etapa 12 — `qa-suite`: tests de contrato y end-to-end
- [ ] Suite separada que valida respuestas con JSON Schema y recorre un pago completo
      contra los servicios levantados con compose.
- **Alcance**: `qa-suite/`. **Fuera**: Playwright, hasta que exista una interfaz web.
- **Tests**: la propia suite contra el entorno de compose.
- **Checkpoint**: frenar y esperar revisión.
