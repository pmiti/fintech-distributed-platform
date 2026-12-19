<!--
Guía general del monorepo (entorno: documentación).

RESPONSABILIDAD
Puerta de entrada al repositorio: qué servicios hay, cómo ejecutar el sistema y cómo
preparar el entorno de desarrollo. Lo específico de cada servicio (variables, tests,
endpoints) vive en el README de ese servicio; acá solo se enlaza.

POO/SOLID: no aplica.

LIMITACIONES
- Hoy existen ledger-service y payments-service; el resto figura como pendiente.
- La raíz no tiene `.env.example`: docker-compose.yml trae valores por defecto de
  desarrollo (cada servicio tiene el suyo para correr fuera de Docker).
- "Ejecutar el sistema" cubre solo lo implementado (APIs del ledger y de pagos con
  sus bases).

Entrevista: "lo común (clonar, infraestructura, convenciones) se documenta una vez en
la raíz; lo propio de cada servicio, junto a su código, para que no se desactualicen
N copias".
-->

# fintech-distributed-platform

Plataforma fintech distribuida (monorepo). Cada servicio es dueño de su base de datos.

## Servicios

| Servicio | Responsabilidad | Estado | Documentación |
|---|---|---|---|
| `ledger-service` | Core contable (cuentas y saldos). PostgreSQL | Implementado | [README](services/ledger-service/README.md) |
| `payments-service` | Orquestador de transferencias (saga con compensación). PostgreSQL; Redis pendiente | Implementado (API REST, PostgreSQL, cliente HTTP del ledger); Redis pendiente | [README](services/payments-service/README.md) |
| `audit-worker` | Auditoría asíncrona. Celery + MongoDB + S3 (LocalStack) | Pendiente | — |
| `qa-suite` | Control de calidad (Pytest, JSON Schema, Playwright) | Pendiente | — |

La arquitectura interna de cada servicio (`domain/`, `application/`, `infrastructure/`,
`api/`) se explica en el encabezado de cada archivo y en `docker-compose.yml`.

## Plataformas

- **Usuarios (solo ejecutar):** Windows o WSL2. En Windows con Docker Desktop puede
  ir más lento que dentro de WSL2.
- **Desarrolladores:** WSL2 (Ubuntu). Es el único entorno probado: el `Makefile` y
  los comandos de este README son bash y no funcionan en PowerShell. Windows nativo
  no está soportado para desarrollar.
- macOS no está probado ni soportado por ahora.

## Ejecutar el sistema (sin entorno de desarrollo)

Solo necesitás [Docker](https://docs.docker.com/get-docker/) con Docker Compose.

```bash
git clone <URL-del-repositorio>
cd fintech-distributed-platform
docker compose up -d --build
```

Cuando termine (la primera vez tarda por la construcción de la imagen):

- Ledger: documentación interactiva <http://127.0.0.1:8000/docs> y estado
  <http://127.0.0.1:8000/health>

Los puertos se publican solo en `127.0.0.1`: no quedan expuestos a la red.

Documentación de la API de pagos: <http://127.0.0.1:8002/docs> (estado:
<http://127.0.0.1:8002/health>). `payments-service` llama al ledger por la red interna
de compose (`http://ledger-service:8000`), así que ambos deben estar arriba. Probar el
flujo completo (crear cuentas, fondearlas y pagar) está en el
[README de payments-service](services/payments-service/README.md#probar-el-flujo-completo).

```bash
docker compose logs -f ledger-service payments-service   # ver logs
docker compose down                     # detener (los datos se conservan)
docker compose down -v                  # detener y BORRAR los datos
```

Las credenciales por defecto son solo para desarrollo. Para cambiar la contraseña de
la base, definí `LEDGER_DB_PASSWORD` antes de levantar (en tu shell o en un `.env` en
la raíz).

## Preparar el entorno de desarrollo

Trabajá dentro de WSL2 (Ubuntu): cloná el repo en el sistema de archivos de WSL
(por ejemplo `~/proyectos`), no en `/mnt/c`, que es mucho más lento.

Requisitos:

- [`uv`](https://docs.astral.sh/uv/) para dependencias y entornos virtuales. No hace
  falta instalar Python a mano: el repo fija la versión (3.12) en `.python-version` y
  `uv` la descarga si no la encuentra.
- Docker con Docker Compose
- GNU make (en Ubuntu/WSL: `sudo apt install make`)

Pasos:

```bash
git clone <URL-del-repositorio>
cd fintech-distributed-platform

# Infraestructura compartida: las bases de cada servicio.
docker compose up -d ledger-db payments-db

# Dependencias del servicio en el que vas a trabajar.
cd services/ledger-service
uv sync
```

Desde ahí seguí con el [README del ledger-service](services/ledger-service/README.md):
`.env`, migraciones (`make migrate`, `make migrate-test`), tests (`make test-all`),
ejecución local (`make run`, puerto 8000) y la base descartable `ledger_test`.

En WSL, si Docker da "permission denied" sobre el socket, iniciá Docker Desktop y
ejecutá los comandos con `sg docker -c "<comando>"`.

Para `payments-service`, seguí su [README](services/payments-service/README.md):
`.env`, migraciones (`make migrate`, `make migrate-test`), tests (`make test-all`) y
ejecución local (`make run`, puerto 8002).

## Integración continua

[`ci.yml`](.github/workflows/ci.yml) corre en cada pull request y en cada push a
`main`: tipos, tests y build de Docker de cada servicio (en un PR, solo de los que
cambiaron). Para que un PR en rojo no se pueda mergear, hay que marcar a mano en GitHub
el check `ci-success` como obligatorio en la protección de la rama `main`.

## Convenciones

Las reglas del proyecto (stack, arquitectura por capas, documentación didáctica en
español dentro de cada archivo) están en [`CLAUDE.md`](CLAUDE.md).
