"""Resumen con HMAC del email y la IP de los contadores de intentos (ADR-025).

Un SHA-256 sin clave no bastaría: hay pocas IP y los emails se adivinan. La
clave sale de ``SECRET_KEY`` con su propia etiqueta, como la del CSRF. Al
cambiar el secreto, los contadores empiezan de cero y ningún dispositivo es
conocido.
"""

import hashlib
import hmac
import secrets
from datetime import datetime
from ipaddress import IPv6Address, ip_address

# Quien tiene IPv6 suele tener un /64 entero: se cuenta la red, no la dirección.
_IPV6_NETWORK_BITS = 64
_DEVICE_NONCE_BYTES = 16


class HmacThrottleKeys:
    def __init__(self, secret_key: str) -> None:
        self._key = hashlib.sha256(b"kapataz-throttle:" + secret_key.encode("utf-8")).digest()

    def email(self, email: str) -> str:
        return self._digest("email", email)

    def ip(self, ip: str) -> str:
        return self._digest("ip", _network(ip))

    def new_device_token(self, credentials: str, expires_at: datetime) -> str:
        device = f"{secrets.token_hex(_DEVICE_NONCE_BYTES)}.{int(expires_at.timestamp())}"
        return f"{device}.{self._sign_device(device, credentials)}"

    def known_device(self, token: str, credentials: str, now: datetime) -> str | None:
        device, _, signature = token.rpartition(".")
        # La firma, antes de leer el plazo: después de ella, el contenido es nuestro.
        if not hmac.compare_digest(
            signature.encode("utf-8", errors="surrogatepass"),
            self._sign_device(device, credentials).encode("ascii"),
        ):
            return None
        nonce, _, expires_at = device.partition(".")
        return self._digest("device", nonce) if now.timestamp() < int(expires_at) else None

    def _sign_device(self, device: str, credentials: str) -> str:
        return self._digest("device-token", f"{credentials}:{device}")

    def _digest(self, kind: str, value: str) -> str:
        message = f"{kind}:{value}".encode("utf-8", errors="surrogatepass")
        return hmac.new(self._key, message, hashlib.sha256).hexdigest()


def _network(ip: str) -> str:
    try:
        address = ip_address(ip)
    except ValueError:
        # No es una dirección (un socket, el cliente de las pruebas): tal cual.
        return ip
    if isinstance(address, IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return f"{int(address) >> (128 - _IPV6_NETWORK_BITS):x}::/{_IPV6_NETWORK_BITS}"
    return str(address)
