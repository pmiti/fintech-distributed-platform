"""Endpoints REST de pagos. El composition root inyecta las dependencias.

RESPONSABILIDAD (capa: api)
Recibir requests ya validados, ejecutar el caso de uso dentro de una transacción y
armar la respuesta (código HTTP incluido).

POO / SOLID
- D: create_router() recibe `transaction` y `check_database` como callables; este
  módulo no importa SQLAlchemy ni httpx.
- I: el health check recibe solo una función que devuelve bool, no el engine.
- S: no hay reglas de negocio ni mapeo de errores de dominio (eso está en errors.py).

CÓDIGOS DE POST /api/v1/payments
- 201: se creó un pago nuevo, aunque haya terminado FAILED, COMPENSATED o
  COMPENSATION_FAILED: la orden existe y quedó persistida; el resultado de la saga
  está en el campo status.
- 200: reintento idempotente (misma Idempotency-Key y mismos datos); devuelve el pago
  ya existente sin tocar el ledger.
- 409: la clave ya se usó con datos distintos.
- 422: entrada inválida, o Idempotency-Key ausente, vacía o de más de 255 caracteres.

CONCURRENCIA CON LA MISMA CLAVE
Dos requests simultáneos insertan el PENDING; el segundo INSERT espera hasta que el
primero confirma y la base lo rechaza (UNIQUE). El repositorio lo traduce a
DuplicateIdempotencyKeyError y aquí se reintenta UNA vez en una transacción nueva:
ahora la clave existe, así que el caso de uso devuelve el pago ganador (200) o lanza
IdempotencyConflictError (409). Nunca llega a 500 por esta carrera, y el perdedor no
llega a llamar al ledger (falla en el primer save, antes del débito).

EN LA ENTREVISTA
"Los endpoints son delgados: traducen HTTP a dominio (Money) y dominio a HTTP
(PaymentResponse)".
Límites: toda la saga corre en UNA transacción, así que se mantiene una conexión de
la base abierta durante las llamadas HTTP al ledger (hasta ledger_timeout_seconds por
llamada). Es simple y atómico para el estado local, pero limita la concurrencia con
un ledger lento, y si el proceso cae a mitad de la saga el rollback borra el PENDING.
Alternativa para producción: confirmar el PENDING antes de llamar al ledger y un job
de recuperación.
Ojo: aquí se comenta con # porque el docstring de un endpoint se publica en OpenAPI
(/docs).
"""

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Response, status

from src.api.schemas import CreatePaymentRequest, HealthResponse, PaymentResponse
from src.application.use_cases import CreatePaymentResult, PaymentUseCases
from src.domain.exceptions import DuplicateIdempotencyKeyError
from src.domain.value_objects import Money

# Una unidad de trabajo: abre la transacción, entrega los casos de uso y hace COMMIT
# al salir (o ROLLBACK si hubo una excepción).
Transaction = Callable[[], AbstractAsyncContextManager[PaymentUseCases]]


def create_router(
    transaction: Transaction,
    check_database: Callable[[], Awaitable[bool]],
) -> APIRouter:
    router = APIRouter()

    @router.post(
        "/api/v1/payments",
        response_model=PaymentResponse,
        status_code=status.HTTP_201_CREATED,
        responses={
            200: {"model": PaymentResponse, "description": "Idempotent replay"},
            409: {"description": "Idempotency-Key reused with different data"},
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

        async def attempt() -> CreatePaymentResult:
            # El COMMIT ocurre al salir del bloque, antes de devolver la respuesta.
            async with transaction() as use_cases:
                return await use_cases.create.execute(
                    idempotency_key,
                    body.source_account_id,
                    body.destination_account_id,
                    amount,
                )

        try:
            result = await attempt()
        except DuplicateIdempotencyKeyError:
            # Otro request ganó la carrera por la misma clave. Su transacción ya está
            # confirmada: en una transacción nueva se recupera su pago.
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
        async with transaction() as use_cases:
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
