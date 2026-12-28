"""Enlaces que se envían por email y abren una pantalla de la SPA.

Siempre con el dominio configurado, nunca con la cabecera ``Host`` (P-01).
"""

from dataclasses import dataclass
from urllib.parse import urlencode

# Rutas de la SPA (``frontend/src/app/router.ts``).
EMAIL_VERIFICATION_PATH = "/verificar-email"
PASSWORD_RESET_PATH = "/restablecer"  # noqa: S105 - es una ruta, no un secreto
RECOVERY_PATH = "/recuperar"


@dataclass(frozen=True, slots=True)
class AccountLinkBuilder:
    public_base_url: str

    def email_verification(self, token: str) -> str:
        return self._url(EMAIL_VERIFICATION_PATH, token)

    def password_reset(self, token: str) -> str:
        return self._url(PASSWORD_RESET_PATH, token)

    def recovery(self) -> str:
        """Donde se pide un enlace: sin token, cualquiera puede abrirla."""
        return self._url(RECOVERY_PATH)

    def _url(self, path: str, token: str | None = None) -> str:
        query = "" if token is None else f"?{urlencode({'token': token})}"
        return f"{self.public_base_url.rstrip('/')}{path}{query}"
