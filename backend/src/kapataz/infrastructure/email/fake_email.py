"""FakeEmail: no envía los emails; solo deja constancia en el log, sin datos.

No los guarda: también corre en la app con ``EMAIL_BACKEND=fake``, y una app
de demostración no debe acumular en memoria destinatarios ni enlaces. Las
pruebas que leen el enlace usan ``tests/fakes/recording.py`` (M-05 del
Bloque 1).
"""

import structlog

from kapataz.domain.accounts.email_address import EmailAddress

_log = structlog.get_logger(__name__)


class FakeEmail:
    async def send_email_verification(self, to: EmailAddress, verification_url: str) -> None:
        # Ni el destinatario ni el enlace van al log (ADR-015), ni se guardan.
        del to, verification_url
        self._skip("email_verification")

    async def send_password_reset(self, to: EmailAddress, reset_url: str) -> None:
        del to, reset_url
        self._skip("password_reset")

    async def send_password_changed(self, to: EmailAddress, recovery_url: str) -> None:
        del to, recovery_url
        self._skip("password_changed")

    async def send_second_factor_blocked(self, to: EmailAddress, recovery_url: str) -> None:
        del to, recovery_url
        self._skip("second_factor_blocked")

    async def send_second_factor_activated(self, to: EmailAddress, recovery_url: str) -> None:
        del to, recovery_url
        self._skip("second_factor_activated")

    async def send_recovery_codes_renewed(self, to: EmailAddress, recovery_url: str) -> None:
        del to, recovery_url
        self._skip("recovery_codes_renewed")

    async def send_second_factor_removed(self, to: EmailAddress, recovery_url: str) -> None:
        del to, recovery_url
        self._skip("second_factor_removed")

    def _skip(self, kind: str) -> None:
        _log.info("email_omitido", reason="EMAIL_BACKEND=fake", kind=kind)
