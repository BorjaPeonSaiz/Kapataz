"""El contrato de la zona de superadministración, aparte del de la app (ADR-031, K8)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import schemathesis
from hypothesis import HealthCheck, settings
from schemathesis.python.asgi import ASGIClient

from kapataz.api.app import platform_openapi
from kapataz.api.csrf import CSRF_HEADER
from kapataz.api.platform_gate import SESSION_PATH
from tests.contract.test_openapi_schemathesis import BASE_URL, CHECKS, NO_AUTH_LIMITS
from tests.platform_support import ADMIN_EMAIL, ADMIN_PASSWORD, Zone
from tests.support import harness, make_settings

if TYPE_CHECKING:
    from collections.abc import Iterator

TOOL = Path(__file__).resolve().parents[2] / "tools" / "export_openapi.py"


@pytest.mark.infra("contrato OpenAPI de la zona de superadministración (ADR-031)")
def test_el_contrato_exportado_de_la_zona_coincide_con_la_app():
    spec = importlib.util.spec_from_file_location("export_openapi", TOOL)
    assert spec is not None
    assert spec.loader is not None
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    exported = tool.PLATFORM_OPENAPI_PATH.read_text(encoding="utf-8")
    assert exported == tool.render(platform_openapi()), (
        "docs/api/openapi-plataforma.json está desactualizado: ejecuta "
        "`uv run python tools/export_openapi.py` desde backend/."
    )


class _Admin:
    """Cliente de schemathesis con la sesión de la zona abierta."""

    def __init__(self, zone: Zone, client: ASGIClient) -> None:
        self.zone = zone
        self.client = client

    def headers(self) -> dict[str, str]:
        """Vuelve a entrar si un caso anterior cerró la sesión."""
        if self.client.get(SESSION_PATH).status_code != 200:
            app_csrf = self.zone.h.cookies.csrf_name
            assert self.client.get("/api/auth/csrf").status_code == 204
            body = {"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD, "code": self.zone.code()}
            token = str(self.client.cookies.get(app_csrf))
            entered = self.client.post(SESSION_PATH, json=body, headers={CSRF_HEADER: token})
            assert entered.status_code == 204, entered.text
        return {CSRF_HEADER: str(self.client.cookies.get(self.zone.cookies.csrf_name))}


@pytest.fixture(scope="module")
def admin() -> Iterator[_Admin]:
    with harness(
        make_settings(cookie_secure=False), base_url=BASE_URL, auth_limits=NO_AUTH_LIMITS
    ) as h:
        app: Any = h.app
        with ASGIClient(app, base_url=BASE_URL) as client:
            yield _Admin(Zone(h), client)


@pytest.fixture(scope="module")
def zone_schema(admin: _Admin) -> Any:
    loaded = schemathesis.openapi.from_dict(platform_openapi())
    loaded.app = admin.zone.h.app
    loaded.config.update(base_url=BASE_URL)
    return loaded


schema = schemathesis.pytest.from_fixture("zone_schema")


@pytest.mark.req("RF-SA-01", "RF-SA-02", "RF-SA-03", "RF-SA-05")
@pytest.mark.owasp("A10")
@schema.exclude(path=SESSION_PATH, method="POST").parametrize()
@settings(
    max_examples=25,
    derandomize=True,
    deadline=None,
    database=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
def test_la_zona_cumple_su_contrato_openapi(case: Any, admin: _Admin) -> None:
    headers = admin.headers()
    case.call_and_validate(session=admin.client, headers=headers, checks=CHECKS)
