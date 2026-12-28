"""El segundo factor por la API: activarlo y entrar con él (RF-AC-04)."""

from datetime import timedelta
from typing import Any

import httpx2

from kapataz.application.ports.email import AccountEmailKind
from tests.access_support import totp_code
from tests.support import STRONG_PASSWORD, Harness


def code_now(h: Harness, secret: str) -> str:
    """Un código sin usar: espera al paso siguiente, como quien mira la app."""
    h.clock.advance(timedelta(seconds=30))
    return totp_code(secret, h.clock.now())


def confirm(h: Harness, action: str, code: str, password: str = STRONG_PASSWORD) -> httpx2.Response:
    body = {"password": password, "code": code}
    return h.post(f"/api/auth/second-factor/{action}", body)


def prepare(h: Harness) -> dict[str, Any]:
    response = h.post("/api/auth/second-factor/setup")
    assert response.status_code == 200, response.text
    setup: dict[str, Any] = response.json()
    return setup


def activate(h: Harness) -> tuple[str, list[str]]:
    """Con la sesión abierta. Da el secreto y los códigos de recuperación."""
    secret = prepare(h)["secret"]
    response = confirm(h, "activate", code_now(h, secret))
    assert response.status_code == 200, response.text
    assert [email.kind for email in h.deliver_emails()][-1:] == [
        AccountEmailKind.SECOND_FACTOR_ACTIVATED
    ]
    return secret, response.json()["recovery_codes"]


def password_step(h: Harness, email: str, password: str = STRONG_PASSWORD) -> httpx2.Response:
    return h.post("/api/auth/login", {"email": email, "password": password})


def code_step(h: Harness, code: str) -> httpx2.Response:
    return h.post("/api/auth/login/second-factor", {"code": code})
