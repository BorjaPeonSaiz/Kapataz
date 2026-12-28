"""El operador quita el segundo factor a quien no tiene móvil ni códigos (K6, ADR-025)."""

from kapataz.application.ports.email import AccountEmailKind
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.errors import SecondFactorStateError, UserNotFoundError
from kapataz.domain.accounts.model import UserId


class RemoveSecondFactor:
    """Queda en ``platform_audit_events``, en la misma transacción, y avisa por email.

    Quién lo pide se comprueba antes y fuera de aquí. La contraseña sigue
    igual: sin ella, quitarlo no deja entrar a nadie.
    """

    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, raw_email: str) -> UserId:
        email = EmailAddress.parse(raw_email)
        async with self._uow_factory() as uow:
            user = await uow.accounts.get_user_by_email(email)
            if user is None:
                raise UserNotFoundError("No hay ninguna cuenta con ese email.")
            if not await uow.accounts.remove_second_factor_as_operator(user.id):
                raise SecondFactorStateError("Esa cuenta no tiene segundo factor.")
            await uow.account_emails.enqueue(AccountEmailKind.SECOND_FACTOR_REMOVED, user.id)
            await uow.commit()
        return user.id
