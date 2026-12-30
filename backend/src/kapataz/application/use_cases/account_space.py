"""En qué cuenta trabaja la sesión: la del usuario o su demostración (E1, ADR-024, S3-09).

El espacio es un dato de la sesión y lo cambia solo ``SwitchAccountSpace``. El
id del espacio de demostración no llega nunca de fuera: se deriva del de la
cuenta del usuario (``demo_tenant_id``) y se comprueba que su fila es la de un
espacio de demostración de esa cuenta.
"""

from dataclasses import dataclass

from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.domain.accounts.errors import DemoSpaceUnavailableError
from kapataz.domain.accounts.model import (
    AccountSpace,
    AuthenticatedUser,
    Tenant,
    TenantId,
    demo_tenant_id,
)


async def demo_tenant_of(uow: UnitOfWork, account_id: TenantId) -> Tenant | None:
    """La demostración de la cuenta, entera o a medio cargar. Deja fijado ese espacio (RLS)."""
    demo_id = demo_tenant_id(account_id)
    await uow.set_tenant(demo_id)
    tenant = await uow.accounts.get_tenant(demo_id)
    return tenant if tenant is not None and tenant.is_demo_of(account_id) else None


async def demo_space_of(uow: UnitOfWork, account_id: TenantId) -> TenantId | None:
    """El espacio de demostración en el que se puede entrar, o None. Lo deja fijado (RLS).

    Uno a medio cargar no cuenta: nadie trabaja en una demostración incompleta.
    """
    tenant = await demo_tenant_of(uow, account_id)
    return None if tenant is None or tenant.demo_loading_since is not None else tenant.id


class SwitchAccountSpace:
    """Entra en la demostración o vuelve a la cuenta del usuario, en la sesión actual.

    Solo cambia la sesión: en qué cuenta trabaja desde ahora lo dice, como
    siempre, ``AuthenticateSession``.
    """

    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, user: AuthenticatedUser, space: AccountSpace) -> None:
        async with self._uow_factory() as uow:
            if (
                space is AccountSpace.DEMO
                and await demo_space_of(uow, user.paying_tenant_id) is None
            ):
                raise DemoSpaceUnavailableError("La cuenta no tiene datos de ejemplo.")
            await uow.accounts.set_session_space(user.session_id, space)
            await uow.commit()


@dataclass(frozen=True, slots=True)
class SpaceStatus:
    """Lo que la SPA necesita para enseñar la demostración y el botón de emitir."""

    demo_available: bool
    can_issue: bool


class GetSpaceStatus:
    def __init__(self, uow_factory: UnitOfWorkFactory, *, real_invoicing: bool) -> None:
        self._uow_factory = uow_factory
        self._real_invoicing = real_invoicing

    async def execute(self, user: AuthenticatedUser) -> SpaceStatus:
        in_demo = user.space is AccountSpace.DEMO
        async with self._uow_factory() as uow:
            available = in_demo or await demo_space_of(uow, user.tenant_id) is not None
        # ``can_issue`` solo es para la pantalla: lo que manda es ``IssueInvoice`` (ADR-012).
        return SpaceStatus(demo_available=available, can_issue=in_demo or self._real_invoicing)
