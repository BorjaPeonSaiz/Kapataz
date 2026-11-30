"""F-08: APP_ENV obligatoria y health check que exige /openapi.json con 404 en producción."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from kapataz import healthcheck
from kapataz.infrastructure.settings import Settings
from tests.support import TEST_SECRET_KEY, harness, make_settings

pytestmark = [pytest.mark.req("RNF-12"), pytest.mark.owasp("A02")]

ROOT = Path(__file__).resolve().parents[3]


def test_sin_app_env_la_configuracion_no_se_carga(monkeypatch):
    monkeypatch.delenv("APP_ENV", raising=False)
    with pytest.raises(ValidationError, match="app_env"):
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            database_url="postgresql://kapataz_app:x@localhost:5432/kapataz",
            secret_key=TEST_SECRET_KEY,
        )


def test_app_env_no_admite_otros_valores():
    with pytest.raises(ValidationError, match="app_env"):
        make_settings(app_env="produccion")


def _fetch_from(statuses: dict[str, int | None]):
    def fetch(path: str, _timeout: float) -> int | None:
        return statuses[path]

    return fetch


@pytest.mark.parametrize("app_env", ["production", None, "otra-cosa"])
def test_fuera_de_local_el_health_check_exige_404_en_openapi_y_docs(app_env):
    exposed = _fetch_from({"/api/health": 200, "/openapi.json": 200, "/docs": 200})
    hidden = _fetch_from({"/api/health": 200, "/openapi.json": 404, "/docs": 404})

    found = healthcheck.problems(app_env, exposed)
    assert len(found) == 2
    assert all("404" in problem for problem in found)
    assert healthcheck.problems(app_env, hidden) == []


def test_en_local_el_health_check_solo_mira_api_health():
    fetch = _fetch_from({"/api/health": 200})
    assert healthcheck.problems("local", fetch) == []


@pytest.mark.parametrize("status", [503, None])
def test_el_health_check_falla_si_api_health_no_responde_200(status):
    fetch = _fetch_from({"/api/health": status, "/openapi.json": 404, "/docs": 404})
    assert healthcheck.problems("production", fetch) == [f"/api/health responde {status}"]


def test_la_app_de_produccion_pasa_el_health_check_y_la_local_no(tmp_path):
    """El mismo health check contra la app de verdad, con su SPA delante."""
    (tmp_path / "index.html").write_text("<!doctype html><title>Kapataz</title>")

    def checks(app_env: str) -> list[str]:
        with harness(make_settings(app_env=app_env), static_dir=tmp_path) as h:
            return healthcheck.problems(
                "production", lambda path, _timeout: h.client.get(path).status_code
            )

    assert checks("production") == []
    assert len(checks("local")) == 2


def test_dockerfile_y_compose_usan_el_health_check_y_exigen_app_env():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    api = compose.split("\n  kapataz:\n", 1)[1].split("\n  kapataz-worker:", 1)[0]

    assert 'CMD ["python", "-m", "kapataz.healthcheck"]' in dockerfile
    assert 'test: ["CMD", "python", "-m", "kapataz.healthcheck"]' in api
    assert 'APP_ENV: "${APP_ENV:?' in compose
    for template in (".env.local.example", ".env.production.example", "backend/.env.example"):
        lines = (ROOT / template).read_text(encoding="utf-8").splitlines()
        assert any(line.startswith("APP_ENV=") and line != "APP_ENV=" for line in lines)
