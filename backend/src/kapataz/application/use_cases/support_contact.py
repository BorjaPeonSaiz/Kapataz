"""La dirección de soporte, para quien la necesite (RF-SA-08, K6)."""

from kapataz.application.ports.persistence import UnitOfWorkFactory


class SupportContact:
    """Se da también sin sesión: quien pierde el móvil y los códigos no puede entrar."""

    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def email(self) -> str | None:
        async with self._uow_factory() as uow:
            return (await uow.platform.settings()).support_email
