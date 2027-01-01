"""Envío de los emails de la cuenta, en el worker (F-03, P-13, ADR-025, ADR-026)."""

from collections.abc import Awaitable, Callable
from uuid import UUID

from kapataz.application.ports.email import AccountEmailKind, EmailPort
from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.use_cases.account_links import AccountLinkBuilder
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.model import EMAIL_VERIFICATION_TTL, PASSWORD_RESET_TTL, UserId
from kapataz.domain.accounts.tokens import hash_token, new_secret_token
from kapataz.domain.clock import Clock
from kapataz.domain.platform.admin import PlatformAdminId


class SendAccountEmail:
    """Genera el token al enviar y guarda su resumen antes de que salga el enlace.

    Si el envío se repite, cada vez lleva un token nuevo: vale el último enlace
    de esa petición. El plazo cuenta desde el envío.
    """

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        email: EmailPort,
        clock: Clock,
        links: AccountLinkBuilder,
    ) -> None:
        self._uow_factory = uow_factory
        self._email = email
        self._clock = clock
        self._links = links
        # Los que solo avisan: todos con el enlace para pedir otra contraseña.
        self._notices = {
            AccountEmailKind.PASSWORD_CHANGED: email.send_password_changed,
            AccountEmailKind.SECOND_FACTOR_ACTIVATED: email.send_second_factor_activated,
            AccountEmailKind.SECOND_FACTOR_REMOVED: email.send_second_factor_removed,
            AccountEmailKind.SECOND_FACTOR_BLOCKED: email.send_second_factor_blocked,
            AccountEmailKind.RECOVERY_CODES_RENEWED: email.send_recovery_codes_renewed,
        }

    async def execute(self, kind: AccountEmailKind, reference: UUID) -> bool:
        """Si ha enviado algo. Lanza ``EmailDeliveryError`` si el SMTP lo rechaza."""
        match kind:
            case AccountEmailKind.VERIFICATION:
                return await self._verification(reference)
            case AccountEmailKind.PASSWORD_RESET:
                return await self._password_reset(reference)
            case AccountEmailKind.PLATFORM_CODE_FAILED:
                return await self._platform_notice(reference)
            case _:
                return await self._notice(reference, self._notices[kind])

    async def _verification(self, request_id: UUID) -> bool:
        token, now = new_secret_token(), self._clock.now()
        async with self._uow_factory() as uow:
            request = await uow.accounts.get_email_verification_for_update(request_id)
            if request is None or request.email is None or not request.is_usable(now):
                return False
            # El registro se puede cerrar con la petición aún en la cola (RN-13).
            email = EmailAddress(request.email)
            policy = await uow.platform.registration_policy(email)
            if not policy.allows(email):
                return False
            await uow.accounts.issue_email_verification(
                request_id, hash_token(token), now + EMAIL_VERIFICATION_TTL
            )
            support = await _support(uow)
            await uow.commit()
        await self._email.send_email_verification(
            email, self._links.email_verification(token), support
        )
        return True

    async def _password_reset(self, request_id: UUID) -> bool:
        token, now = new_secret_token(), self._clock.now()
        async with self._uow_factory() as uow:
            request = await uow.accounts.get_password_reset_for_update(request_id)
            if request is None or request.user_id is None or not request.is_usable(now):
                return False
            user = await uow.accounts.get_user(request.user_id)
            if user is None:
                return False
            await uow.accounts.issue_password_reset(
                request_id, hash_token(token), now + PASSWORD_RESET_TTL
            )
            support = await _support(uow)
            await uow.commit()
        await self._email.send_password_reset(
            EmailAddress(user.email), self._links.password_reset(token), support
        )
        return True

    async def _notice(
        self,
        user_id: UUID,
        send: Callable[[EmailAddress, str, EmailAddress | None], Awaitable[None]],
    ) -> bool:
        """Un aviso al usuario, con el enlace para pedir otra contraseña."""
        async with self._uow_factory() as uow:
            user = await uow.accounts.get_user(UserId(user_id))
            support = await _support(uow)
        if user is None:
            return False
        await send(EmailAddress(user.email), self._links.recovery(), support)
        return True

    async def _platform_notice(self, admin_id: UUID) -> bool:
        async with self._uow_factory() as uow:
            admin = await uow.platform.get_admin_for_update(PlatformAdminId(admin_id))
        if admin is None:
            return False
        await self._email.send_platform_code_failed(EmailAddress(admin.email))
        return True


async def _support(uow: UnitOfWork) -> EmailAddress | None:
    address = (await uow.platform.settings()).support_email
    return None if address is None else EmailAddress(address)
