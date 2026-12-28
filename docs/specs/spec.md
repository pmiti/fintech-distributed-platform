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
- Las etapas se revisaron contra prácticas actuales de la industria el 2026-12-18.

Notas: "trabajo por especificación: cada etapa tiene alcance, criterio de
aceptación (tests) y un checkpoint de revisión humana antes del commit".
-->

# Spec: fintech-distributed-platform

## Cómo usar este archivo

- Se trabaja **una etapa por vez**, en orden.
- Cada etapa termina con sus tests en verde y un **Checkpoint**: se frena, se reportan
  los cambios y se espera la revisión humana antes de `git add`, commit o avanzar.
- El commit que implementa cada etapa marca su checkbox `[x]` en este archivo (si la etapa
  tiene varios commits, el que la completa)
  Sin abrir un PR ni una rama aparte solo para eso.
- Tests (desde la carpeta del servicio):
  - **Unitarios**: `make test-unit` (o `uv run pytest`). Para `domain/` y `application/`.
  - **Integración**: `make test-all` (unit + integración contra la base descartable
    `*_test`). Para `infrastructure/`, `api/`, queries, migraciones, y llamadas entre
    servicios o colas. Requiere `docker compose up -d ledger-db payments-db`, más la
    infraestructura que agregue cada etapa (Redis, emulador AWS, MongoDB).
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

### Etapa 1 — CI con GitHub Actions
- [x] Pipeline que, en cada `pull_request` y `push` a `main`, verifica tipos, tests y
      build de Docker de los servicios, para que ninguna etapa siguiente se integre en
      rojo.
- **Alcance**:
  - `.github/workflows/ci.yml` con cabecera en español (regla de documentación) y:
    - `permissions: contents: read` (mínimo privilegio) y `concurrency` que cancela
      runs viejos del mismo PR; `timeout-minutes` en cada job.
    - Job `changes` con `dorny/paths-filter`: en PR corre solo el servicio que cambió;
      si cambia `.github/workflows/**`, corren ambos; en `push` a `main`, siempre ambos.
    - Jobs `ledger-service` y `payments-service` (condicionados por `changes`):
      `astral-sh/setup-uv` con caché por `uv.lock` (Python según `.python-version`),
      `uv sync --locked` (falla si `uv.lock` no coincide con `pyproject.toml`),
      `make typecheck`, `make test-all` y `docker build` del `Dockerfile` del servicio
      (Buildx con caché de GitHub Actions, sin push).
    - Service container `postgres:16-alpine` (misma imagen que compose) con health
      check, usuario/contraseña/base `*_test` iguales a los del `Makefile` y el puerto
      publicado en `5433` (ledger) / `5434` (payments): así `make test-all` corre sin
      sobrescribir `TEST_DATABASE_URL` y la URL sigue definida en un solo lugar.
    - Job `actionlint`: valida el propio workflow (expresiones, contextos), no solo la
      sintaxis YAML.
    - Job final `ci-success` (`if: always()`) que falla si algún job requerido falló:
      es el único check a marcar como obligatorio en la protección de `main`, porque un
      job saltado por el path filter no debe bloquear el merge.
  - `.github/dependabot.yml`: actualizaciones semanales de `github-actions` y de `uv`
    en ambos servicios.
  - `README.md` raíz: breve mención al pipeline y a marcar `ci-success` como check
    obligatorio en la protección de rama (configuración manual en GitHub).
- **Fuera**: deploy (Etapa 19), tests E2E entre contenedores (Etapa 18), linter y
      formatter (Etapa 2), escaneo de dependencias con `pip-audit` y la activación de
      secret scanning/push protection (es configuración del repositorio, no un archivo).
- **Tests / Criterio de aceptación**:
  - Local, antes de pushear: `make typecheck` y `make test-all` en ambos servicios, y
    `actionlint` sobre el workflow.
  - En GitHub: el run del PR pasa en verde, y un PR que toca un solo servicio saltea
    los jobs del otro con `ci-success` igual en verde.
- **Checkpoint**: frenar y esperar revisión.

### Etapa 2 — Ruff (linter + formatter) y pre-commit
- [x] Adoptar Ruff, el estándar actual de Python para lint y formato, en ambos
      servicios, y ejecutarlo en local (pre-commit) y en la CI.
- **Alcance**: configuración `[tool.ruff]` en cada `pyproject.toml` (reglas acotadas
      y explicadas, no "todas"), target `make lint` / `make format`, paso
      `ruff check` + `ruff format --check` en `ci.yml`, `.pre-commit-config.yaml` con
      Ruff. El reformateo inicial va en un commit propio, sin cambios de lógica, para
      que el historial siga siendo legible. **Fuera**: cambiar mypy por otro type
      checker.
- **Tests**: `make test-all` y `make typecheck` en ambos servicios siguen en verde tras
      el reformateo; `make lint` sin errores; la CI corre el paso nuevo.
- **Checkpoint**: frenar y esperar revisión.

### Etapa 3 — ledger: `reference_id` reutilizado en otra cuenta responde 409
- [x] Hoy, dos requests con el mismo `reference_id` sobre cuentas distintas chocan en el
      UNIQUE de `ledger_operations` y terminan en 500.
- **Alcance**: traducir ese `IntegrityError` a `IdempotencyConflictError` (409) sin
      efectos parciales. **Fuera**: cambiar el modelo de idempotencia.
- **Tests**: integración (`make test-all` en `ledger-service`), con un test que
      reproduzca el choque.
- **Checkpoint**: frenar y esperar revisión.

### Etapa 4 — payments: confirmar el pago PENDING antes de llamar al ledger
- [x] Hoy toda la saga corre en una transacción: si el proceso cae a mitad, el
      rollback borra el PENDING y un débito ya hecho queda sin rastro local.
- **Alcance**: persistir el PENDING en su propia transacción (commit) y guardar el
      estado final en otra; no mantener la conexión abierta durante la llamada HTTP.
      **Fuera**: la recuperación (Etapas 5 y 6) y los reintentos (Etapa 7).
- **Tests**: integración (`make test-all` en `payments-service`); unitarios si cambia
      el caso de uso.
- **Checkpoint**: frenar y esperar revisión.

### Etapa 5 — payments: caso de uso de recuperación de pagos PENDING huérfanos
- [x] Un caso de uso que toma pagos PENDING más viejos que un umbral y reanuda la
      saga reutilizando los `reference_id` determinísticos (el ledger no repite
      movimientos).
- **Alcance**: `application/` (y, si hace falta, un método nuevo en el `Protocol` del
      repositorio y en el repositorio en memoria). **Fuera**: cómo se dispara.
- **Tests**: unitarios (`make test-unit`) con fakes.
- **Checkpoint**: frenar y esperar revisión.

### Etapa 6 — payments: disparar la recuperación por comando
- [x] Implementar la consulta en PostgreSQL y exponer la recuperación como comando
      ejecutable (script/CLI). La programación periódica llega en la Etapa 9.
- **Alcance**: `infrastructure/` (query de PENDING viejos) y punto de entrada.
- **Tests**: integración (`make test-all` en `payments-service`).
- **Checkpoint**: frenar y esperar revisión.

### Etapa 7 — payments: reintentos con backoff hacia el ledger
- [x] Reintentar los errores transitorios del ledger (timeout, error de conexión, 5xx)
      con backoff exponencial y jitter antes de dar el paso por fallido. Es seguro
      porque cada paso viaja con su `reference_id` determinístico: el ledger no repite
      el movimiento.
- **Alcance**: `infrastructure/http_ledger_gateway.py` (política configurable: intentos
      y espera máxima); los 4xx no se reintentan. **Fuera**: circuit breaker.
- **Tests**: integración del gateway (un 503 seguido de un 200 termina bien; un 409 no
      se reintenta); unitarios si cambia la política.
- **Checkpoint**: frenar y esperar revisión.

> **Criterio de mensajería (Etapas 8 a 14)**: cada herramienta tiene un solo rol.
> - **Redis + Celery/Celery Beat**: solo tareas *internas* de `payments-service`
>   (caché de idempotencia y jobs periódicos). Nunca comunica servicios distintos.
> - **SQS + DLQ**: bus de eventos *entre* microservicios, con un contrato JSON
>   versionado e independiente del lenguaje. `payments-service` no sabe quién consume
>   sus eventos.
> - **MongoDB**: almacenamiento del `audit-worker`. **S3**: archivo histórico.
> - **Emulador AWS**: el código usa el SDK de AWS con `AWS_ENDPOINT_URL`, así el mismo
>   código habla con AWS real o con un emulador local. Desde marzo de 2026 LocalStack
>   exige una cuenta y un auth token (también en CI), así que por defecto se usa
>   **moto server** (gratis, sin cuenta, un solo contenedor `aws` para SQS y S3).
>   LocalStack sigue siendo una opción con su token gratuito para uso no comercial.
> - Cada etapa que agrega infraestructura (Redis, emulador AWS, MongoDB) también
>   extiende `.github/workflows/ci.yml` con el service container que sus tests
>   necesiten.

### Etapa 8 — Redis en el entorno y lock de request en curso en payments
- [x] Agregar `redis` a `docker-compose.yml` y un lock por `Idempotency-Key`: un segundo
      request con la misma clave recibe 409 ("in progress") mientras el primero procesa.
      PostgreSQL (UNIQUE) sigue siendo la fuente de verdad; Redis solo mejora la
      respuesta (si se cae, el servicio sigue funcionando sin lock).
- **Decisión (2026-12-27)**: se descartó la caché de repeticiones (la búsqueda por clave
      única en PostgreSQL ya es rápida) y el rate limiting; el rol de Redis en esta etapa
      es el lock de request en curso.
- **Alcance**: compose, configuración (`REDIS_URL` opcional, TTL del lock), adaptador en
      `infrastructure/` detrás del `Protocol` `IdempotencyLock`, caso de uso y mapeo a
      409. Base lógica 0 para los locks; la 1 queda para el broker (Etapa 9).
      **Fuera**: Celery.
- **Tests**: unitarios con fake (rechazo sin tocar ledger, liberación siempre);
      integración contra Redis real (`TEST_REDIS_URL`, base 15).
- **Checkpoint**: frenar y esperar revisión.

### Etapa 9 — payments: Celery Beat programa la recuperación de PENDING
- [ ] Un worker Celery y un proceso Celery Beat de `payments-service` (Redis como
      broker) que ejecutan periódicamente el caso de uso de la Etapa 5.
- **Alcance**: app Celery y tarea en `infrastructure/` (la tarea solo arma
      dependencias y llama al caso de uso; como las tareas de Celery son síncronas,
      ejecuta el caso de uso async con `asyncio.run`), servicios `payments-worker` y
      `payments-beat` en compose, configuración del intervalo. La tarea debe ser segura
      si dos ejecuciones se solapan (p. ej. `SELECT ... FOR UPDATE SKIP LOCKED` o un
      lock en Redis). **Fuera**: cualquier comunicación con otros servicios.
- **Tests**: integración (la tarea, ejecutada de forma síncrona en el test, recupera un
      PENDING viejo contra la base de test); unitarios si cambia el caso de uso.
- **Checkpoint**: frenar y esperar revisión.

### Etapa 10 — Contrato de eventos de pago y puerto `PaymentEventPublisher`
- [ ] Definir el contrato JSON de los eventos (`PaymentCompleted`, `PaymentFailed`,
      `PaymentCompensated`, `PaymentCompensationFailed`) y el `Protocol`
      `PaymentEventPublisher`, con una implementación en memoria.
- **Alcance**:
  - Sobre del evento: `event_id` (UUID, clave de deduplicación del consumidor),
    `event_type`, `schema_version`, `occurred_at` (UTC), `correlation_id` y `payload`
    (montos como string, igual que en la API).
  - JSON Schema en `contracts/payment-events/v1.json` (fuente del contrato para el
    consumidor y para la Etapa 18).
  - Los eventos se publican **después** de confirmar el estado final en PostgreSQL,
    nunca dentro de la transacción. Limitación aceptada hasta la Etapa 13: si el
    proceso cae entre el commit y la publicación, el evento se pierde.
  - **Fuera**: SQS (Etapa 11).
- **Tests**: unitarios (`make test-unit`): qué evento sale por cada estado final y que
      el JSON generado cumple el schema.
- **Checkpoint**: frenar y esperar revisión.

### Etapa 11 — SQS: cola `payment-events` con DLQ y publicador
- [ ] Servicio `aws` (emulador) en compose con un script de inicialización que crea
      `payment-events` y `payment-events-dlq` (redrive policy con `maxReceiveCount`), y
      un adaptador de `PaymentEventPublisher` que envía a SQS.
- **Alcance**: compose (las colas se crean como infraestructura, no desde la app),
      adaptador en `infrastructure/` con cliente async, configuración
      (`AWS_ENDPOINT_URL`, URL de la cola) y composition root. Cola estándar: entrega
      *at-least-once* y sin orden garantizado (la auditoría no lo necesita). Al
      empezar, verificar que el emulador elegido aplica la redrive policy.
      **Fuera**: el consumidor.
- **Tests**: integración contra el emulador (el mensaje publicado se puede recibir y
      cumple el schema).
- **Checkpoint**: frenar y esperar revisión.

### Etapa 12 — `audit-worker`: consumidor SQS idempotente que guarda en MongoDB
- [ ] Nuevo servicio `services/audit-worker/` con la misma estructura por capas,
      `Makefile` y README; servicio `mongo` en compose.
- **Alcance**: bucle de *long polling* sobre `payment-events`; valida el evento contra
      el schema, lo inserta en MongoDB con índice único en `event_id` (un duplicado se
      ignora) y recién entonces borra el mensaje de SQS. Si falla, no lo borra: SQS lo
      reintenta y, tras `maxReceiveCount` intentos, va a la DLQ. Apagado ordenado
      (SIGTERM: termina el mensaje en curso). Actualizar el encabezado de
      `docker-compose.yml` (hoy describe al worker como Celery + LocalStack).
      **Fuera**: archivado en S3 y reprocesamiento de la DLQ.
- **Tests**: unitarios (mapeo y validación del evento, con fakes); integración contra
      el emulador y MongoDB de test (un mensaje duplicado se guarda una sola vez; uno
      inválido termina en la DLQ).
- **Checkpoint**: frenar y esperar revisión.

### Etapa 13 — (Opcional) Transactional Outbox en payments
- [ ] Eliminar la ventana de pérdida de la Etapa 10: el evento se guarda en una tabla
      `outbox` en la MISMA transacción que el estado final del pago, y una tarea
      periódica de Celery Beat (Etapa 9) lo publica en SQS y lo marca como enviado.
- **Alcance**: migración Alembic de `outbox`, repositorio, tarea de relay. El relay
      puede publicar dos veces (*at-least-once*); el `event_id` y la deduplicación del
      `audit-worker` lo absorben. **Fuera**: CDC (Debezium).
- **Tests**: integración (el evento existe aunque falle SQS, y se publica al
      recuperarse); unitarios si cambia el caso de uso.
- **Checkpoint**: frenar y esperar revisión.

### Etapa 14 — Archivado de auditoría en S3
- [ ] Exportar lotes de eventos de MongoDB a un bucket S3 en el mismo emulador `aws`
      (p. ej. un archivo JSON Lines por día).
- **Alcance**: adaptador S3 detrás de un `Protocol` en el `audit-worker`, bucket creado
      por el script de inicialización del emulador, comando de exportación.
- **Tests**: integración contra el emulador.
- **Checkpoint**: frenar y esperar revisión.

### Etapa 15 — Autenticación JWT
- [ ] Validar un JWT de acceso (OAuth2 / OIDC) en los endpoints públicos de payments.
- **Alcance**: dependencia de FastAPI en `api/` que verifica firma asimétrica (RS256)
      con las claves públicas de un JWKS, `exp`, `iss`, `aud` y un scope por operación
      (p. ej. `payments:write`); configuración del emisor. En los tests, las claves se
      generan localmente. Documentar cómo se autenticaría payments ante el ledger
      (client credentials o red interna), sin implementarlo. **Fuera**: emisión de
      tokens y gestión de usuarios (en producción la hace un proveedor como Keycloak,
      Auth0 o Cognito).
- **Tests**: unitarios de la validación del token (vencido, firma o audiencia
      inválidas, sin scope); integración de los endpoints (401/403).
- **Checkpoint**: frenar y esperar revisión.

### Etapa 16 — Observabilidad: trazas distribuidas con OpenTelemetry
- [ ] Instrumentar ambos servicios y el `audit-worker` con OpenTelemetry (FastAPI,
      httpx, SQLAlchemy) y propagar el contexto (`traceparent`) por HTTP y por los
      atributos de los mensajes SQS, para ver un pago completo como una sola traza.
- **Alcance**: configuración del SDK en `infrastructure/`, `trace_id` en los logs JSON
      (convive con `X-Correlation-ID`), OpenTelemetry Collector y Jaeger en compose.
      **Fuera**: centralizar logs (Loki/ELK).
- **Auditar un pago completo (decisión 2026-12-27, viene de la Etapa 8)**: instrumentar
      también el cliente de Redis (`opentelemetry-instrumentation-redis`), así el
      `SET NX EX` y la liberación del lock aparecen como spans dentro de la traza del
      pago, junto al ledger y PostgreSQL. Además, un log `INFO` cuando un request se
      rechaza por "in progress" (hoy no deja rastro), con `trace_id` y
      `X-Correlation-ID`: una traza dice qué pasó en una transacción y el log da el
      detalle. Redis es telemetría operativa; el registro de negocio de un pago va por
      los eventos del `audit-worker` (Etapas 10 a 12).
- **Tests**: integración con un exportador en memoria (un request genera spans
      encadenados, y el `traceparent` viaja al ledger y en el mensaje SQS; un pago con
      Redis real incluye el span del lock; un rechazo por "in progress" queda en el log).
- **Checkpoint**: frenar y esperar revisión.

### Etapa 17 — Observabilidad: métricas
- [ ] Exponer `/metrics` (Prometheus) en ambos servicios: requests, errores y latencia
      por endpoint (señales RED), más métricas de negocio (pagos por estado final).
      Incluye métricas del lock de request en curso (Etapa 8): locks tomados, rechazos
      por "in progress" y fallos de Redis (fail-open); así se ve en un gráfico si Redis
      intervino en un período.
- **Alcance**: middleware/endpoint en `api/`, Prometheus y un dashboard de Grafana
      versionado en compose. **Fuera**: alertas.
- **Tests**: integración (el endpoint responde y cuenta requests).
- **Checkpoint**: frenar y esperar revisión.

### Etapa 18 — `qa-suite`: tests de contrato y end-to-end
- [ ] Suite separada que valida respuestas y eventos (`contracts/`) con JSON Schema
      y recorre un pago completo contra los servicios levantados con compose.
- **Alcance**: `qa-suite/` y un job de CI que levanta compose y corre la suite en cada
      `push` a `main`. **Fuera**: Playwright, hasta que exista una interfaz web.
- **Tests**: la propia suite contra el entorno de compose, en local y en CI.
- **Checkpoint**: frenar y esperar revisión.

### Etapa 19 — (Opcional) Despliegue: imágenes publicadas y Kubernetes local
- [ ] Publicar las imágenes en GitHub Container Registry desde la CI (solo en `main`,
      etiquetadas con el SHA del commit) y desplegar el sistema en un cluster local
      (`kind`) con manifests de Kubernetes.
- **Alcance**: job de publicación en `ci.yml` (permiso `packages: write` solo en ese
      job), manifests por servicio (Deployment, Service, ConfigMap, Secret, probes de
      liveness/readiness, Job de migración Alembic). **Fuera**: AWS real, Terraform,
      Helm y GitOps (Argo CD).
- **Tests**: el pipeline publica las imágenes; en `kind`, los pods quedan `Ready` y la
      `qa-suite` pasa contra el cluster.
- **Checkpoint**: frenar y esperar revisión.
