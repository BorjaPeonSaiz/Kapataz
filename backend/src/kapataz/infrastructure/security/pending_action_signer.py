"""Firma HMAC-SHA256 de las propuestas del agente (ADR-018, precisiones del Bloque 6).

Adaptador del puerto ``PendingActionSigner`` del dominio. El secreto es propio
de las propuestas: no se comparte con las sesiones ni con ninguna otra firma,
así que una firma de otra parte del sistema nunca vale aquí. Se carga de los
secretos del servidor, fuera del repositorio y de las imágenes (ADR-022); la
conexión con la configuración la hace ``bootstrap.py``.
"""

import hashlib
import hmac
from typing import Final

from kapataz.domain.assistant.pending_action import PendingActionSignature

# 256 bits, el tamaño del bloque de salida de SHA-256: una clave más corta
# debilita el HMAC, y una generada con ``secrets.token_bytes(32)`` ya los tiene.
MIN_SECRET_BYTES: Final = 32


class HmacPendingActionSigner:
    __slots__ = ("_secret",)

    def __init__(self, secret: bytes) -> None:
        if len(secret) < MIN_SECRET_BYTES:
            msg = f"El secreto de las propuestas necesita al menos {MIN_SECRET_BYTES} bytes."
            raise ValueError(msg)
        self._secret = secret

    def __repr__(self) -> str:
        # El secreto no aparece nunca, ni en parte: el repr acaba en trazas.
        return f"{type(self).__name__}(secret=...)"

    def sign(self, message: bytes) -> PendingActionSignature:
        return PendingActionSignature(hmac.new(self._secret, message, hashlib.sha256).hexdigest())

    def verify(self, message: bytes, signature: PendingActionSignature) -> bool:
        expected = hmac.new(self._secret, message, hashlib.sha256).hexdigest()
        # Tiempo constante (ADR-018): el tiempo de la comparación no dice
        # cuántos caracteres de una firma falsa aciertan.
        return hmac.compare_digest(expected, signature.value)
