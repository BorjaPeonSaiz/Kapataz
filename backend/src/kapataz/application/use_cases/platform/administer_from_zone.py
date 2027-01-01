"""Los cambios que se hacen desde la zona: los mismos, y los delicados con el código (K22)."""

from collections.abc import Awaitable, Callable
from dataclasses import replace
from uuid import UUID

from kapataz.application.use_cases.platform.access import AuthenticatedAdmin, ConfirmPlatformCode
from kapataz.application.use_cases.platform.administer import (
    AdministerPlatform,
    check_courtesy_account,
    check_model,
    check_setting,
)
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.ai_usage.model import ModelPrices, MonthlyTokenLimit
from kapataz.domain.platform.admin import SessionAuthor
from kapataz.domain.platform.errors import PlatformCodeRequiredError
from kapataz.domain.platform.settings import PlatformSetting, needs_code


class AdministerFromZone:
    def __init__(self, administer: AdministerPlatform, confirm: ConfirmPlatformCode) -> None:
        self._administer = administer
        self._confirm = confirm

    async def change_setting(
        self,
        admin: AuthenticatedAdmin,
        setting: PlatformSetting,
        raw: str | None,
        *,
        code: str | None,
        legal_closed: bool,
    ) -> None:
        # Antes, todo lo que se sabe sin mirar la base de datos: así una petición mal hecha no
        # gasta el código. Que el modelo esté permitido lo dice la propia función del cambio.
        if needs_code(setting, check_setting(setting, raw, legal_closed=legal_closed)):
            await self._confirm.execute(admin, code)
        await self._confirming_if_asked(
            admin,
            code,
            lambda author: self._administer.change_setting(
                author, setting, raw, legal_closed=legal_closed
            ),
        )

    async def activate_model(
        self,
        admin: AuthenticatedAdmin,
        name: str,
        prices: ModelPrices,
        *,
        reviewed: bool,
        code: str,
    ) -> None:
        check_model(name, reviewed=reviewed)
        await self._confirm.execute(admin, code)
        await self._administer.activate_model(admin.author, name, prices, reviewed=reviewed)

    async def revert_model(self, admin: AuthenticatedAdmin, *, code: str) -> None:
        await self._confirm.execute(admin, code)
        await self._administer.revert_model(admin.author)

    async def change_account_limit(
        self,
        admin: AuthenticatedAdmin,
        tenant_id: TenantId,
        limit: MonthlyTokenLimit | None,
        *,
        code: str | None,
    ) -> None:
        await self._confirming_if_asked(
            admin,
            code,
            lambda author: self._administer.change_account_limit(author, tenant_id, limit),
        )

    async def _confirming_if_asked(
        self,
        admin: AuthenticatedAdmin,
        code: str | None,
        change: Callable[[SessionAuthor], Awaitable[object]],
    ) -> None:
        """Si el cambio sube un límite de IA, no se hace: se confirma el código y se repite.
        Así bajar un límite no pide ni gasta ninguno."""
        try:
            await change(admin.author)
        except PlatformCodeRequiredError:
            await self._confirm.execute(admin, code)
            await change(replace(admin.author, confirmed=True))

    async def create_courtesy_account(
        self, admin: AuthenticatedAdmin, email: str, password: str, *, code: str
    ) -> UserId:
        """Con el código: entra sin registro y gasta IA (S10-53; Borja, 01/01/2027)."""
        check_courtesy_account(email, password)
        await self._confirm.execute(admin, code)
        return await self._administer.create_courtesy_account(admin.author, email, password)

    async def allow_email(self, admin: AuthenticatedAdmin, email: str) -> UUID:
        return await self._administer.allow_email(admin.author, email)

    async def disallow_email(self, admin: AuthenticatedAdmin, email_id: UUID) -> None:
        await self._administer.disallow_email(admin.author, email_id)
