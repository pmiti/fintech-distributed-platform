"""Repositorio en memoria, útil para tests y desarrollo local.

RESPONSABILIDAD (capa: infrastructure)
Implementar el contrato de persistencia con un diccionario.

POO / SOLID
- L: sustituye a un AccountRepository sin cambiar AccountService.
- D: depende de las abstracciones y entidades del dominio.
- Protocol sin herencia: cumple el contrato solo por sus firmas.

EN LA ENTREVISTA
"Es un fake: una implementación real y simple que permite tests rápidos sin base
de datos ni mocks frágiles".
Sé honesto sobre sus límites, porque la sustitución no es total:
1. No bloquea con for_update, así que no sirve para probar concurrencia.
2. Devuelve la misma referencia guardada: un cambio se ve aunque no se llame a
   save(), por lo que no detectaría un save() olvidado.
Eso se cubre con los tests de integración contra PostgreSQL.
"""

from src.domain.entities import Account


class InMemoryAccountRepository:
    """Cumple AccountRepository sin heredar de él."""

    def __init__(self) -> None:
        self._accounts: dict[str, Account] = {}

    async def get_by_id(
        self, account_id: str, for_update: bool = False
    ) -> Account | None:
        # Acepta for_update para respetar la firma del contrato; aquí no hay bloqueo.
        return self._accounts.get(account_id)

    async def save(self, account: Account) -> None:
        self._accounts[account.id] = account
