"""TOTP con pyotp, y su secreto cifrado con AES-256-GCM (RF-AC-04, P-03, K5, ADR-025).

La clave es propia (``SECOND_FACTOR_KEY``) y no está en la base de datos ni en
sus copias: quien lea una copia no puede calcular códigos. De ella salen, con
etiquetas distintas, la del cifrado y la de los resúmenes de los códigos de
recuperación.
"""

import hashlib
import hmac
import secrets
from datetime import datetime
from typing import Final

import pyotp
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from kapataz.application.ports.second_factor import SecondFactorKeyError
from kapataz.domain.accounts.model import UserId
from kapataz.domain.platform.admin import PlatformAdminId

ISSUER: Final = "Kapataz"
STEP_SECONDS: Final = 30
# El anterior y el siguiente: el reloj del móvil y el tiempo de escribirlo.
_MARGIN: Final = (0, -1, 1)
_NONCE_BYTES: Final = 12
# Sin 0, 1, 8, 9, I, L, O ni U: no se confunden al copiarlos a mano. 28 signos: 48 bits con 10.
_RECOVERY_ALPHABET: Final = "ABCDEFGHJKMNPQRSTVWXYZ234567"
_RECOVERY_HALF: Final = 5


class TotpSecondFactorCodes:
    def __init__(self, key: str) -> None:
        self._cipher = AESGCM(_derive(b"kapataz-totp-secret:", key))
        self._recovery_key = _derive(b"kapataz-recovery-code:", key)

    def new_secret(self) -> str:
        return pyotp.random_base32()

    def encrypt(self, secret: str, user_id: UserId | PlatformAdminId) -> bytes:
        nonce = secrets.token_bytes(_NONCE_BYTES)
        return nonce + self._cipher.encrypt(nonce, secret.encode("ascii"), user_id.bytes)

    def decrypt(self, encrypted: bytes, user_id: UserId | PlatformAdminId) -> str:
        nonce, sealed = encrypted[:_NONCE_BYTES], encrypted[_NONCE_BYTES:]
        try:
            return self._cipher.decrypt(nonce, sealed, user_id.bytes).decode("ascii")
        except (InvalidTag, ValueError):
            msg = "El secreto del segundo factor no se cifró con esta clave."
            raise SecondFactorKeyError(msg) from None

    def matching_step(self, secret: str, code: str, at: datetime) -> int | None:
        totp = pyotp.TOTP(secret, interval=STEP_SECONDS)
        current = int(at.timestamp()) // STEP_SECONDS
        matches = [
            current + offset
            for offset in _MARGIN
            if hmac.compare_digest(totp.at((current + offset) * STEP_SECONDS), code)
        ]
        return matches[0] if matches else None

    def app_uri(self, secret: str, account: str) -> str:
        return pyotp.TOTP(secret, interval=STEP_SECONDS).provisioning_uri(
            name=account, issuer_name=ISSUER
        )

    def new_recovery_code(self) -> str:
        halves = (
            "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(_RECOVERY_HALF))
            for _ in range(2)
        )
        return "-".join(halves)

    def recovery_code_hash(self, code: str, user_id: UserId) -> str:
        message = user_id.bytes + code.encode("utf-8", errors="surrogatepass")
        return hmac.new(self._recovery_key, message, hashlib.sha256).hexdigest()


def _derive(label: bytes, key: str) -> bytes:
    return hashlib.sha256(label + key.encode("utf-8")).digest()
