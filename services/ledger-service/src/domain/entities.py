"""Entidades del dominio (Account).

RESPONSABILIDAD (capa: domain)
Una cuenta y sus invariantes: saldo nunca negativo, solo opera si está activa,
el monto debe ser mayor que cero y la moneda debe coincidir.

POO / SOLID
- Encapsulamiento: _balance se expone con una property de solo lectura y la API
  pública solo lo cambia con credit() y debit(). El guion bajo es una convención:
  Python no impide el acceso privado.
- Entidad vs. Value Object: Account tiene identidad (id) y cambia con el tiempo;
  Money se define solo por su valor. Por eso Account NO es un dataclass frozen.
- Composición: reutiliza las reglas de Money (misma moneda, no negativo) en vez de
  duplicarlas.
- S: contiene reglas de negocio de una cuenta; nada de persistencia ni HTTP.

EN LA ENTREVISTA
"Tell, don't ask: el servicio no lee el saldo para decidir; le pide a la cuenta
que debite y ella decide. Así evito un modelo anémico, donde las reglas terminan
repartidas por los servicios".
"""

from src.domain.exceptions import (
    InactiveAccountError,
    InsufficientFundsError,
    InvalidAmountError,
)
from src.domain.value_objects import Money


class Account:
    """Agregado Account: su saldo cambia mediante credit() y debit()."""

    # Una cuenta nueva siempre nace con saldo cero: el constructor no acepta saldo.
    def __init__(self, account_id: str, currency: str, active: bool = True) -> None:
        self._id = account_id
        self._balance = Money.zero(currency)
        self._active = active

    @classmethod
    def restore(cls, account_id: str, balance: Money, active: bool) -> "Account":
        """Reconstruye una cuenta ya persistida. Es solo para repositorios.

        Es un classmethod (constructor alternativo): permite cargar un saldo
        guardado sin exponer un setter de saldo.
        """
        account = cls(account_id=account_id, currency=balance.currency, active=active)
        account._balance = balance
        return account

    @property
    def id(self) -> str:
        return self._id

    @property
    def balance(self) -> Money:
        return self._balance

    @property
    def currency(self) -> str:
        return self._balance.currency

    @property
    def is_active(self) -> bool:
        return self._active

    # Reglas comunes de credit() y debit() en un solo lugar (DRY).
    def _validate_operation(self, amount: Money) -> None:
        if not self._active:
            raise InactiveAccountError(f"Account {self._id} is inactive")
        if amount.is_zero():
            raise InvalidAmountError("Amount must be greater than zero")

    def credit(self, amount: Money) -> None:
        self._validate_operation(amount)
        # add() lanza error si la moneda difiere o si el saldo superaría el tope de
        # Money; en ambos casos el saldo queda intacto.
        self._balance = self._balance.add(amount)

    def debit(self, amount: Money) -> None:
        self._validate_operation(amount)
        # Se comprueba antes de restar para lanzar InsufficientFundsError, que es más
        # expresivo que el InvalidAmountError de un Money negativo. Si falla, el saldo
        # queda intacto. Esta validación NO evita por sí sola las race conditions: de eso
        # se encarga el bloqueo de fila del repositorio.
        if not self._balance >= amount:  # lanza error si la moneda difiere
            raise InsufficientFundsError(
                f"Balance {self._balance.amount} is lower than {amount.amount}"
            )
        self._balance = self._balance.subtract(amount)

    def deactivate(self) -> None:
        self._active = False
