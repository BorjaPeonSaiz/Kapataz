"""LLM03: el modelo solo lo cambia el superadministrador, y siempre queda registrado."""

import ast
import re
from pathlib import Path

import pytest

import kapataz
from tests.platform_support import ADMIN_EMAIL, PRICES, Zone
from tests.support import harness

pytestmark = [
    pytest.mark.req("RF-SA-02", "RF-SA-06"),
    pytest.mark.owasp("LLM03"),
]
NEW = "modelo-nuevo-1"
SOURCE = Path(kapataz.__file__).parent


def _model(h) -> str | None:
    return h.memory_uow.state.platform_settings[1].claude_model


def _changes(zone: Zone) -> list[tuple[object, ...]]:
    return [
        (c["action"], c["admin_email"], c["old_value"], c["new_value"])
        for c in zone.get("changes")["items"]
        if c["action"] != "admin_created"
    ]


def test_llm03_cambio_de_modelo_registrado():
    with harness() as h:
        h.memory_uow.set_platform(claude_model="modelo-viejo-1")
        zone = Zone(h).enter()

        # Uno que nadie ha activado no se puede poner, aunque exista.
        refused = zone.set("claude_model", NEW, code=zone.code())
        assert (refused.status_code, refused.json()["type"]) == (
            422,
            "/problemas/modelo-no-permitido",
        )
        assert (_model(h), _changes(zone)) == ("modelo-viejo-1", [])

        activated = zone.activate(NEW)
        assert activated.status_code == 200, activated.text
        assert activated.json()["allowed_models"] == [{"name": NEW, "prices": PRICES}]
        assert _model(h) == NEW

        reverted = zone.call("POST", "models/revert", {"code": zone.code()})
        assert reverted.json()["allowed_models"] == []
        assert _model(h) == "modelo-viejo-1"
        with_prices = "entrada 4, salida 20, escritura de caché 5, lectura de caché 0.2"
        assert _changes(zone) == [
            ("model_reverted", ADMIN_EMAIL, NEW, "modelo-viejo-1"),
            ("model_activated", ADMIN_EMAIL, "modelo-viejo-1", f"{NEW} ({with_prices})"),
        ]
        # Tras volver, el que se deja tampoco se puede poner sin activarlo otra vez.
        assert zone.set("claude_model", NEW, code=zone.code()).status_code == 422


@pytest.mark.parametrize("code", ["000000", "no", None])
def test_sin_el_codigo_no_cambia_el_modelo(code):
    with harness() as h:
        zone = Zone(h).enter()
        assert zone.activate(NEW, code=code).status_code == 422
        assert zone.call("POST", "models/revert", {"code": code}).status_code == 422
        assert _model(h) is None
        assert _changes(zone) == []


def test_un_codigo_no_vale_para_dos_cambios():
    with harness() as h:
        zone = Zone(h).enter()
        code = zone.code()
        assert zone.activate(NEW, code=code).status_code == 200
        again = zone.activate("modelo-nuevo-2", code=code)
        assert again.json()["type"] == "/problemas/codigo-de-confirmacion-incorrecto"
        assert _model(h) == NEW


def test_sin_marcar_que_se_ha_revisado_no_se_activa():
    with harness() as h:
        zone = Zone(h).enter()
        response = zone.activate(NEW, reviewed=False)
        assert response.json()["type"] == "/problemas/modelo-sin-revisar"
        assert _model(h) is None


@pytest.mark.parametrize("price", ["0", "-1", "1e3", "NaN", "10000", "1.00001", "", 4])
def test_un_precio_que_no_vale_no_activa_el_modelo(price):
    with harness() as h:
        zone = Zone(h).enter()
        response = zone.activate(NEW, prices={**PRICES, "input": price})
        assert response.status_code == 422
        assert _model(h) is None


def test_ningun_nombre_de_modelo_esta_fijado_en_el_codigo():
    """El modelo sale siempre de ``platform_settings`` (ADR-031). En un comentario sí se nombra."""
    fixed = [
        f"{path.name}:{node.lineno}"
        for path in SOURCE.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and re.fullmatch(r"claude-[a-z0-9.-]+", node.value)
    ]
    assert fixed == []
