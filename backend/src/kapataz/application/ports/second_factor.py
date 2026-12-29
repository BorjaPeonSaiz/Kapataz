"""Cálculos del segundo factor: secreto, códigos y QR (RF-AC-04, ADR-025)."""

from datetime import datetime
from typing import Protocol

from kapataz.domain.accounts.model import UserId
from kapataz.domain.platform.admin import PlatformAdminId


class SecondFactorKeyError(Exception):
    """El secreto guardado no se puede descifrar: la clave del servidor es otra (K5)."""


class SecondFactorCodes(Protocol):
    """El secreto solo existe en claro mientras se calcula, y al enseñarlo al prepararlo."""

    def new_secret(self) -> str:
        """En base 32, como la escriben las apps de códigos."""
        ...

    def encrypt(self, secret: str, user_id: UserId | PlatformAdminId) -> bytes:
        """Atado al usuario: copiado a otro, no se descifra."""
        ...

    def decrypt(self, encrypted: bytes, user_id: UserId | PlatformAdminId) -> str:
        """Lanza ``SecondFactorKeyError`` si no se cifró con esta clave para ese usuario."""
        ...

    def matching_step(self, secret: str, code: str, at: datetime) -> int | None:
        """El paso de 30 segundos al que corresponde el código: el actual, el anterior o el
        siguiente. Si no es de ninguno, ``None``.
        """
        ...

    def app_uri(self, secret: str, account: str) -> str:
        """El enlace ``otpauth:`` que abren las apps de códigos y que lleva el QR."""
        ...

    def new_recovery_code(self) -> str:
        """Uno nuevo, tal como se enseña (con su guion)."""
        ...

    def recovery_code_hash(self, code: str, user_id: UserId) -> str:
        """Resumen con clave de un código ya normalizado: sin ella no se puede adivinar."""
        ...


class QrEncoder(Protocol):
    def matrix(self, text: str) -> tuple[str, ...]:
        """Las filas del QR, sin margen: «1» es un cuadro oscuro y «0», uno claro."""
        ...
