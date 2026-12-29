"""La zona de superadministración en las pruebas: un superadministrador y su navegador."""

import asyncio
from datetime import timedelta
from typing import Any
from uuid import uuid4

import httpx2

from kapataz.api.app import platform_openapi
from kapataz.api.csrf import CSRF_HEADER
from kapataz.api.platform_gate import SESSION_PATH, PlatformCookies
from kapataz.application.ports.platform import AdminCredentials
from kapataz.bootstrap import build_second_factor_codes
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.platform.admin import PlatformAdminId
from tests.access_support import totp_code
from tests.fakes.memory_platform import MemoryPlatformOperator
from tests.support import Harness, fast_hasher

ADMIN_EMAIL = "admin@example.com"
ADMIN_PASSWORD = "contrasena-de-la-zona-de-pruebas"
# Un secreto TOTP inventado, en base 32.
ADMIN_SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
PRICES = {"input": "4", "output": "20", "cache_creation": "5", "cache_read": "0.2"}


def zone_routes() -> list[tuple[str, str]]:
    """Todas las de su contrato, con ids al azar en lugar de sus parámetros."""
    return [
        (
            method.upper(),
            path.replace("{setting}", "grace_days")
            .replace("{account_id}", str(uuid4()))
            .replace("{email_id}", str(uuid4())),
        )
        for path, operations in platform_openapi()["paths"].items()
        for method in operations
    ]


class Zone:
    """La página de la zona: su cookie, su CSRF y la app de códigos."""

    def __init__(self, h: Harness) -> None:
        self.h = h
        self.cookies = PlatformCookies(secure=h.settings.cookie_secure)
        codes = build_second_factor_codes(h.settings)
        admin_id = PlatformAdminId(uuid4())
        credentials = AdminCredentials(
            encrypted_secret=codes.encrypt(ADMIN_SECRET, admin_id),
            used_step=0,
            password_hash=asyncio.run(fast_hasher().hash(ADMIN_PASSWORD)),
        )
        asyncio.run(
            MemoryPlatformOperator(h.memory_uow).create_admin(
                admin_id, EmailAddress(ADMIN_EMAIL), credentials
            )
        )

    def code(self) -> str:
        """Uno sin usar: espera al paso siguiente."""
        self.h.clock.advance(timedelta(seconds=30))
        return totp_code(ADMIN_SECRET, self.h.clock.now())

    def log_in(self, **changes: Any) -> httpx2.Response:
        body = {"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD, "code": self.code(), **changes}
        return self.h.post(SESSION_PATH, body)

    def enter(self) -> "Zone":
        response = self.log_in()
        assert response.status_code == 204, response.text
        return self

    def call(self, method: str, path: str, json: Any = None) -> httpx2.Response:
        token = self.h.client.cookies.get(self.cookies.csrf_name) or ""
        return self.h.client.request(
            method, f"/api/platform/{path}", json=json, headers={CSRF_HEADER: token}
        )

    def get(self, path: str) -> Any:
        response = self.call("GET", path)
        assert response.status_code == 200, response.text
        return response.json()

    def set(self, setting: str, value: str | None, **rest: Any) -> httpx2.Response:
        return self.call("PUT", f"settings/{setting}", {"value": value, **rest})

    def activate(self, name: str, **changes: Any) -> httpx2.Response:
        body = {"name": name, "prices": PRICES, "reviewed": True, "code": self.code(), **changes}
        return self.call("POST", "models/activate", body)
