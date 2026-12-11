"""Contratos de repositorio (tipado estructural, segregados por responsabilidad).

RESPONSABILIDAD (capa: domain)
Definir QUÉ necesita el negocio de la persistencia, sin decir CÓMO se implementa.

POO / SOLID
- I: AccountReader y AccountWriter están separados (la consulta y el registro de
  operaciones para idempotencia viven en cada lado según lean o escriban); un consumidor de solo lectura
  no depende de save(). AccountRepository compone ambos.
- D: el dominio define el contrato y la infraestructura se adapta a él
  (PostgresAccountRepository e InMemoryAccountRepository).
- typing.Protocol (polimorfismo sin herencia): una clase cumple el protocolo si
  tiene métodos con firmas compatibles, sin declararlo ni heredar de él.

EN LA ENTREVISTA
"Protocol es duck typing verificable por un type checker (mypy, pyright). En
ejecución Python no comprueba nada. Con ABC exigiría herencia explícita y fallaría
al instanciar una clase incompleta; elegí Protocol para que los adaptadores no
dependan de una clase base".
Precisión: este proyecto todavía no tiene un type checker entre sus dependencias.
"""

from typing import Protocol
from uuid import UUID

from src.domain.entities import Account
from src.domain.operations import LedgerOperation


# async desde el contrato: encaja con SQLAlchemy async sin tener que romperlo.
class AccountReader(Protocol):
    async def get_by_id(
        self, account_id: str, for_update: bool = False
    ) -> Account | None:
        """Devuelve la cuenta, o None si no existe.

        Se pasa for_update=True cuando la cuenta se va a modificar: la
        implementación debe bloquear a otros escritores hasta que termine la
        unidad de trabajo actual. El caso de uso pide el bloqueo; la
        infraestructura decide cómo hacerlo.
        """
        # "..." es el cuerpo vacío habitual en un Protocol: solo importa la firma.
        ...

    async def get_operation(self, reference_id: UUID) -> LedgerOperation | None:
        """Devuelve el movimiento ya registrado con ese reference_id, o None."""
        ...


class AccountWriter(Protocol):
    async def save(self, account: Account) -> None: ...

    async def record_operation(self, operation: LedgerOperation) -> None:
        """Registra el movimiento en la misma unidad de trabajo que el save()."""
        ...


class AccountRepository(AccountReader, AccountWriter, Protocol):
    """Contrato completo de lectura y escritura.

    Hay que volver a incluir Protocol en las bases; si no, sería una clase normal.
    """
