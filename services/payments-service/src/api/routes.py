"""Endpoints REST de pagos. El composition root inyecta las dependencias.

RESPONSABILIDAD (capa: api)
Recibir requests ya validados, ejecutar el caso de uso (sin manejar transacciones: las
abre el repositorio) y armar la respuesta (código HTTP incluido).

POO / SOLID
- D: create_router() recibe los casos de uso ya armados y `check_database` como callable; este
  módulo no importa SQLAlchemy ni httpx.
- I: el health check recibe solo una función que devuelve bool, no el engine.
- S: no hay reglas de negocio ni mapeo de errores de dominio (eso está en errors.py).

CÓDIGOS DE POST /api/v1/payments
- 201: se creó un pago nuevo, aunque haya terminado FAILED, COMPENSATED o
  COMPENSATION_FAILED: la orden existe y quedó persistida; el resultado de la saga
  está en el campo status.
- 200: reintento idempotente (misma Idempotency-Key y mismos datos); devuelve el pago
  ya existente sin tocar el ledger.
- 409: la clave ya se usó con datos distintos, o otro request con la misma clave todavía
  se está procesando (el cliente puede reintentar más tarde: el mensaje lo distingue).
- 422: entrada inválida, o Idempotency-Key ausente, vacía o de más de 255 caracteres.

CONCURRENCIA CON LA MISMA CLAVE
Con Redis, el segundo request recibe 409 "in progress" mientras el primero procesa (lock
en el caso de uso). La garantía real sigue siendo la base: sin Redis, o si el lock
venció, pasa lo siguiente. Dos requests simultáneos insertan el PENDING; el segundo INSERT espera hasta que el
primero confirma y la base lo rechaza (UNIQUE). El repositorio lo traduce a
DuplicateIdempotencyKeyError y aquí se reintenta UNA vez:
ahora la clave existe, así que el caso de uso devuelve el pago ganador (200) o lanza
IdempotencyConflictError (409). Nunca llega a 500 por esta carrera, y el perdedor no
llega a llamar al ledger (falla en el primer save, antes del débito).

NOTAS
"Los endpoints son delgados: traducen HTTP a dominio (Money) y dominio a HTTP
(PaymentResponse)".
Límites: el PENDING se confirma en su propia transacción antes de llamar al ledger y el
estado final en otra, así que no se retiene una conexión durante el HTTP y una caída
a mitad de la saga deja el PENDING visible. Pero nadie lo recupera todavía (pendiente:
job de recuperación) y, entre el débito y el estado final, el pago figura PENDING
aunque el dinero ya se movió.
Ojo: aquí se comenta con # porque el docstring de un endpoint se publica en OpenAPI
(/docs).
"""

from collections.abc import Awaitable, Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Response, status

from src.api.schemas import CreatePaymentRequest, HealthResponse, PaymentResponse
from src.application.use_cases import CreatePaymentResult, PaymentUseCases
from src.domain.exceptions import DuplicateIdempotencyKeyError
from src.domain.value_objects import Money


def create_router(
    use_cases: PaymentUseCases,
    check_database: Callable[[], Awaitable[bool]],
) -> APIRouter:
    router = APIRouter()

    @router.post(
        "/api/v1/payments",
        response_model=PaymentResponse,
        status_code=status.HTTP_201_CREATED,
        responses={
            200: {"model": PaymentResponse, "description": "Idempotent replay"},
            409: {"description": "Idempotency-Key reused with different data, or in progress"},
        },
    )
    async def create_payment(
        body: CreatePaymentRequest,
        response: Response,
        # Se requiere el header; 255 es el largo de la columna idempotency_key.
        idempotency_key: Annotated[
            str, Header(alias="Idempotency-Key", min_length=1, max_length=255)
        ],
    ) -> PaymentResponse:
        # Construir Money aquí activa las validaciones del dominio.
        amount = Money(body.amount, body.currency)

        # Cada save() del repositorio ya hace su COMMIT: no hay transacción aquí.
        async def attempt() -> CreatePaymentResult:
            return await use_cases.create.execute(
                idempotency_key,
                body.source_account_id,
                body.destination_account_id,
                amount,
            )

        try:
            result = await attempt()
        except DuplicateIdempotencyKeyError:
            # Otro request ganó la carrera por la misma clave. Su PENDING ya está
            # confirmado: al repetir, la clave existe y se recupera su pago.
            result = await attempt()
        if not result.created:
            response.status_code = status.HTTP_200_OK
        return PaymentResponse.from_entity(result.payment)

    @router.get(
        "/api/v1/payments/{payment_id}",
        response_model=PaymentResponse,
        responses={404: {"description": "Payment not found"}},
    )
    async def get_payment(payment_id: UUID) -> PaymentResponse:
        return PaymentResponse.from_entity(await use_cases.get.execute(payment_id))

    # Health check: 200 si la base responde, 503 si no. No depende del ledger: un
    # health que falla por otro servicio provoca reinicios en cascada.
    @router.get(
        "/health",
        response_model=HealthResponse,
        responses={503: {"model": HealthResponse}},
    )
    async def health(response: Response) -> HealthResponse:
        if await check_database():
            return HealthResponse(status="ok", database="up")
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HealthResponse(status="unavailable", database="down")

    return router
