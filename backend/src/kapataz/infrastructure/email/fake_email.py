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
        _log.info("email_no_enviado", reason="EMAIL_BACKEND=fake", kind="email_verification")
