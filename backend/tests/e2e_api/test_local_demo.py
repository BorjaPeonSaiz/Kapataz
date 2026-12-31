"""La demostración del arranque local (``deploy/local-demo.sh``), contra la API de verdad."""

import io
from collections.abc import Mapping

import pytest

from kapataz import local_demo
from tests.documents_api_support import log_in
from tests.support import STRONG_PASSWORD, Harness, harness, make_settings

pytestmark = pytest.mark.req("RF-CF-04")

EMAIL = "demo@example.com"


def _sender(h: Harness) -> local_demo.Send:
    def send(
        method: str, path: str, body: bytes | None, headers: Mapping[str, str]
    ) -> local_demo.Reply:
        # Sin las cookies del cliente de pruebas: las lleva el módulo.
        h.client.cookies.clear()
        response = h.client.request(method, path, content=body, headers=dict(headers))
        return local_demo.Reply(response.status_code, response.headers.get_list("set-cookie"))

    return send


@pytest.mark.parametrize("secure", [False, True])
def test_carga_los_datos_y_cierra_su_sesion(secure):
    with harness(make_settings(cookie_secure=secure)) as h:
        log_in(h, EMAIL)
        h.client.cookies.clear()

        local_demo.load(EMAIL, STRONG_PASSWORD, "electricista", _sender(h))

        h.client.cookies.clear()
        assert h.client.get("/api/auth/csrf").status_code == 204
        assert h.log_in(EMAIL).status_code == 204
        assert h.client.get("/api/auth/me").json()["demo_available"] is True
        # La de log_in del principio y la de ahora: la del módulo está cerrada.
        assert len(h.client.get("/api/auth/sessions").json()["items"]) == 2


def test_si_no_se_cierra_la_sesion_avisa_pero_los_datos_estan(capsys):
    def send(
        _method: str, path: str, _body: bytes | None, _headers: Mapping[str, str]
    ) -> local_demo.Reply:
        status = {"/api/auth/space": 200, "/api/auth/logout": 500}.get(path, 204)
        return local_demo.Reply(status, [])

    local_demo.load(EMAIL, STRONG_PASSWORD, "electricista", send)

    assert "sigue abierta" in capsys.readouterr().err


def test_dice_en_que_paso_falla():
    with harness() as h:
        log_in(h, EMAIL)
        send = _sender(h)
        with pytest.raises(local_demo.LocalDemoError, match=r"al entrar.* 401"):
            local_demo.load(EMAIL, "otra contraseña", "electricista", send)
        with pytest.raises(local_demo.LocalDemoError, match=r"al cargar los datos.* 422"):
            local_demo.load(EMAIL, STRONG_PASSWORD, "carpintero", send)


@pytest.mark.parametrize("app_env", [None, "production"])
def test_fuera_del_entorno_local_no_hace_nada(app_env, monkeypatch, capsys):
    if app_env is None:
        monkeypatch.delenv("APP_ENV", raising=False)
    else:
        monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.setattr(local_demo, "load", lambda *_: pytest.fail("no debe cargar"))
    assert local_demo.main() == 1
    assert "APP_ENV=local" in capsys.readouterr().err


def test_la_entrada_son_tres_lineas(monkeypatch, capsys):
    calls: list[tuple[str, ...]] = []
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setattr(local_demo, "load", lambda *args: calls.append(args))

    monkeypatch.setattr("sys.stdin", io.StringIO(f"{EMAIL}\nsecreta\nalbanil\n"))
    assert local_demo.main() == 0
    assert calls == [(EMAIL, "secreta", "albanil")]

    monkeypatch.setattr("sys.stdin", io.StringIO(f"{EMAIL}\n"))
    assert local_demo.main() == 1
    assert "tres líneas" in capsys.readouterr().err
