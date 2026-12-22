"""Tokens CSRF firmados y ligados a la sesión, para el doble envío (ADR-025, F-07).

El token es ``nonce.firma``, con la firma HMAC de la clave del servidor sobre
el nonce y la cookie de sesión que había al emitirlo (o ninguna). Quien consiga
fijar cookies en el navegador no puede fabricar uno válido: no tiene la clave,
y uno que obtenga con su propia sesión no sirve con la de la víctima. Al
iniciar o cerrar sesión, el servidor entrega otro token ligado a la nueva.
"""

import base64
import hashlib
import hmac
import secrets

CSRF_HEADER = "X-CSRF-Token"
# Métodos que no cambian nada: no llevan CSRF ni el espacio de la pestaña.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
_NONCE_BYTES = 32


class CsrfTokens:
    def __init__(self, secret_key: str) -> None:
        self._key = hashlib.sha256(b"kapataz-csrf:" + secret_key.encode("utf-8")).digest()

    def issue(self, session_token: str | None) -> str:
        nonce = secrets.token_urlsafe(_NONCE_BYTES)
        return f"{nonce}.{self._sign(nonce, session_token)}"

    def is_valid(self, token: str | None, session_token: str | None) -> bool:
        """Firmado por este servidor para esa cookie de sesión (o para ninguna)."""
        if not token or token.count(".") != 1:
            return False
        nonce, signature = token.split(".")
        # Se compara en bytes: compare_digest rechaza str con caracteres no ASCII.
        return bool(nonce) and hmac.compare_digest(
            signature.encode("utf-8"), self._sign(nonce, session_token).encode("utf-8")
        )

    def matches(self, cookie: str | None, header: str | None, session_token: str | None) -> bool:
        if not cookie or not header:
            return False
        same = hmac.compare_digest(cookie.encode("utf-8"), header.encode("utf-8"))
        return same and self.is_valid(cookie, session_token)

    def _sign(self, nonce: str, session_token: str | None) -> str:
        # La sesión entra resumida: 64 caracteres hexadecimales, o nada sin
        # sesión. El nonce no lleva «:», así que el mensaje no es ambiguo.
        binding = hashlib.sha256(session_token.encode("utf-8")).hexdigest() if session_token else ""
        message = f"{binding}:{nonce}".encode()
        digest = hmac.new(self._key, message, hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
