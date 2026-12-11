"""Repositorio en memoria, útil para tests y desarrollo local.

RESPONSABILIDAD (capa: infrastructure)
Implementar el contrato de persistencia con diccionarios (cuentas y operaciones
de idempotencia por reference_id).

POO / SOLID
- L: sustituye a un AccountRepository sin cambiar AccountService.
- D: depende de las abstracciones y entidades del dominio.
- Protocol sin herencia: cumple el contrato solo por sus firmas.

EN LA ENTREVISTA
"Es un fake: una implementación real y simple que permite tests rápidos sin base
de datos ni mocks frágiles".
"Guarda y devuelve copias, como una base real: un cambio que no pasa por save() no
se persiste, así que un test unitario detecta un save() olvidado".
Sé honesto sobre sus límites, porque la sustitución no es total:
1. No bloquea con for_update, así que no sirve para probar concurrencia.
2. No tiene transacciones: no hay rollback si un caso de uso falla después de un
   save() (tampoco de un record_operation()).
Eso se cubre con los tests de integración contra PostgreSQL.
"""

from uuid import UUID

from src.domain.entities import Account
from src.domain.operations import LedgerOperation


class InMemoryAccountRepository:
    """Cumple AccountRepository sin heredar de él."""

    def __init__(self) -> None:
        self._accounts: dict[str, Account] = {}
        self._operations: dict[UUID, LedgerOperation] = {}

    async def get_by_id(
        self, account_id: str, for_update: bool = False
    ) -> Account | None:
        # Acepta for_update para respetar la firma del contrato; aquí no hay bloqueo.
        stored = self._accounts.get(account_id)
        return None if stored is None else self._copy(stored)

    async def save(self, account: Account) -> None:
        self._accounts[account.id] = self._copy(account)

    async def get_operation(self, reference_id: UUID) -> LedgerOperation | None:
        # LedgerOperation es frozen: se puede compartir sin copiarla.
        return self._operations.get(reference_id)

    async def record_operation(self, operation: LedgerOperation) -> None:
        # Como el UNIQUE de Postgres: registrar dos veces un reference_id es un bug
        # del llamador (el caso de uso consulta antes), así que falla en voz alta.
        if operation.reference_id in self._operations:
            raise ValueError(f"reference_id {operation.reference_id} already recorded")
        self._operations[operation.reference_id] = operation

    # Copia vía restore() (igual que el repositorio de Postgres al leer una fila).
    # Money es inmutable, así que se puede compartir sin copiarlo.
    @staticmethod
    def _copy(account: Account) -> Account:
        return Account.restore(account.id, account.balance, account.is_active)
