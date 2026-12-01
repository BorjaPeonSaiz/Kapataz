"""Verificación del email con un enlace de un solo uso (RF-AC-01, ADR-025)."""

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.password_change import replace_password
from kapataz.domain.accounts.errors import InvalidVerificationLinkError
from kapataz.domain.accounts.tokens import hash_token
from kapataz.domain.clock import Clock


class VerifyEmail:
    """Activa la cuenta con la contraseña del registro que pidió el enlace (F-02).

    Si alguien registró antes el mismo email con otra contraseña, la dueña del
    buzón, al registrarse y abrir su enlace, se queda con la suya. Los demás
    enlaces pendientes del usuario dejan de valer, y un enlace de una cuenta ya
    verificada no cambia nada.
    """

    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(self, token: str) -> None:
        now = self._clock.now()
        token_hash = hash_token(token)
        async with self._uow_factory() as uow:
            found = await uow.accounts.get_email_verification(token_hash)
            if found is None:
                raise InvalidVerificationLinkError("Enlace no válido.")
            # Primero el usuario y después el enlace: dos verificaciones del
            # mismo usuario con enlaces distintos se ponen en cola sin
            # bloquearse una a otra, y la segunda ve la cuenta ya verificada.
            user = await uow.accounts.get_user_for_update(found.user_id)
            verification = await uow.accounts.get_email_verification_for_update(token_hash)
            if (
                user is None
                or user.is_verified
                or verification is None
                or verification.password_hash is None
                or not verification.is_usable(now)
            ):
                raise InvalidVerificationLinkError("Enlace no válido.")
            await uow.accounts.mark_email_verification_used(verification.id, now)
            await uow.accounts.discard_pending_email_verifications(user.id, now)
            await replace_password(uow, user.id, verification.password_hash, now=now)
            await uow.accounts.mark_email_verified(user.id, now)
            await uow.commit()
