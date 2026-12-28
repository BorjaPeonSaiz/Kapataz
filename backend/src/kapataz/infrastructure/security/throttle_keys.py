"""Resumen con HMAC del email y la IP de los contadores de intentos (ADR-025).

Un SHA-256 sin clave no bastaría: hay pocas IP y los emails se adivinan. La
clave sale de ``SECRET_KEY`` con su propia etiqueta, como la del CSRF. Al
cambiar el secreto, los contadores empiezan de cero.
"""

import hashlib
import hmac
from ipaddress import IPv6Address, ip_address

# Quien tiene IPv6 suele tener un /64 entero: se cuenta la red, no la dirección.
_IPV6_NETWORK_BITS = 64


class HmacThrottleKeys:
    def __init__(self, secret_key: str) -> None:
        self._key = hashlib.sha256(b"kapataz-throttle:" + secret_key.encode("utf-8")).digest()

    def email(self, email: str) -> str:
        return self._digest("email", email)

    def ip(self, ip: str) -> str:
        return self._digest("ip", _network(ip))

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
