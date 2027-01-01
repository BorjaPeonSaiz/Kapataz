"""Los cambios de la plataforma, desde la zona o desde el servidor (ADR-031, K8, K9).

El mismo caso de uso para los dos: cambia el autor, que decide con qué permisos
se escribe. La confirmación con el código (K22) la pide la zona antes de llegar
aquí (``confirm_code``); en el servidor, el acceso ya es la confirmación.
"""

from uuid import UUID, uuid4

from kapataz.application.ports.platform import NewCourtesyAccount, PlatformChangesScope
from kapataz.application.ports.security import PasswordHasher
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.accounts.password_policy import check_password_policy
from kapataz.domain.ai_usage.model import ModelPrices, MonthlyTokenLimit
from kapataz.domain.platform.admin import PlatformAuthor
from kapataz.domain.platform.errors import LegalPendingError, ModelNotReviewedError
from kapataz.domain.platform.settings import (
    PlatformSetting,
    opens_registration,
    parse_model_name,
    parse_setting,
)


def check_setting(setting: PlatformSetting, raw: str | None, *, legal_closed: bool) -> str | None:
    """El valor, ya normalizado. ``legal_closed``: quien abre el registro dice que no queda
    ningún pendiente legal (RN-13)."""
    value = parse_setting(setting, raw)
    if opens_registration(setting, value) and not legal_closed:
        raise LegalPendingError("Falta confirmar que los pendientes legales están cerrados.")
    return value


def check_model(raw_name: str, *, reviewed: bool) -> str:
    """El nombre. ``reviewed``: quien lo activa ha mirado su retención y sus cambios (ADR-005)."""
    name = parse_model_name(raw_name)
    if not reviewed:
        raise ModelNotReviewedError("Falta mirar la retención y los cambios del modelo.")
    return name


def check_courtesy_account(raw_email: str, password: str) -> EmailAddress:
    """El email, ya normalizado, con una contraseña que cumple la política."""
    email = EmailAddress.parse(raw_email)
    check_password_policy(password)
    return email


class AdministerPlatform:
    def __init__(self, changes: PlatformChangesScope, hasher: PasswordHasher) -> None:
        self._changes = changes
        self._hasher = hasher

    async def change_setting(
        self,
        author: PlatformAuthor,
        setting: PlatformSetting,
        raw: str | None,
        *,
        legal_closed: bool = False,
    ) -> bool:
        """``False`` si ya valía eso."""
        value = check_setting(setting, raw, legal_closed=legal_closed)
        async with self._changes(author) as changes:
            return await changes.change_setting(setting, value)

    async def activate_model(
        self, author: PlatformAuthor, raw_name: str, prices: ModelPrices, *, reviewed: bool
    ) -> None:
        name = check_model(raw_name, reviewed=reviewed)
        async with self._changes(author) as changes:
            await changes.activate_model(name, prices)

    async def revert_model(self, author: PlatformAuthor) -> None:
        async with self._changes(author) as changes:
            await changes.revert_model()

    async def change_account_limit(
        self, author: PlatformAuthor, tenant_id: TenantId, limit: MonthlyTokenLimit | None
    ) -> bool:
        """``None``: vuelve a valerle el de la plataforma."""
        async with self._changes(author) as changes:
            return await changes.change_account_limit(
                tenant_id, None if limit is None else limit.tokens
            )

    async def create_courtesy_account(
        self, author: PlatformAuthor, raw_email: str, password: str
    ) -> UserId:
        """Ya verificada y sin pasar por la política de registro (RN-13, RF-SA-04)."""
        email = check_courtesy_account(raw_email, password)
        account = NewCourtesyAccount(
            tenant_id=TenantId(uuid4()),
            user_id=UserId(uuid4()),
            email=email,
            password_hash=await self._hasher.hash(password),
        )
        async with self._changes(author) as changes:
            await changes.create_courtesy_account(account)
        return account.user_id

    async def allow_email(self, author: PlatformAuthor, raw_email: str) -> UUID:
        email = EmailAddress.parse(raw_email)
        async with self._changes(author) as changes:
            return await changes.allow_email(uuid4(), email)

    async def disallow_email(self, author: PlatformAuthor, email_id: UUID) -> None:
        async with self._changes(author) as changes:
            await changes.disallow_email(email_id)
