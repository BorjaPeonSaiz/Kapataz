"""La API de la zona de superadministración (RF-SA-01 a RF-SA-08, ADR-031)."""

import asyncio
from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from kapataz.api.app import platform_openapi
from kapataz.application.ports.ai_usage import AiUsageEntry, AiUsageStatus
from kapataz.application.ports.structured_llm import LlmRoute
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.ai_usage.model import TokenCount
from tests.demo_support import add_demo_space
from tests.fakes.memory_uow import AiUsageRecord
from tests.platform_support import ADMIN_EMAIL, ADMIN_SECRET, Zone
from tests.support import START, STRONG_PASSWORD, harness

pytestmark = pytest.mark.req("RF-SA-01")


def _register(h, *emails: str) -> dict[str, TenantId]:
    for email in emails:
        h.register_and_verify(email)
    return {user.email: user.tenant_id for user in h.memory_uow.state.users.values()}


def _spend(h, tenant_id: TenantId, model: str, tokens: TokenCount, *, at=START) -> None:
    entry = AiUsageEntry(
        id=uuid4(),
        tenant_id=tenant_id,
        route=LlmRoute.CHAT,
        source_document_id=None,
        reserved_tokens=0,
        started_at=at,
    )
    h.memory_uow.state.ai_usage[entry.id] = AiUsageRecord(
        entry, AiUsageStatus.COMPLETED, model=model, tokens=tokens
    )


def test_quien_ha_entrado():
    with harness() as h:
        zone = Zone(h).enter()
        body = zone.get("session")
    assert body["email"] == ADMIN_EMAIL
    assert set(body) == {"email", "expires_at"}


# ------------------------------------------------------------ ajustes


@pytest.mark.req("RF-SA-03", "RF-SA-06")
def test_un_ajuste_cambia_para_todos_y_queda_registrado_con_su_autor():
    with harness() as h:
        zone = Zone(h).enter()
        body = zone.set("ai_account_token_limit", "1000").json()
        assert body["ai_account_token_limit"] == 1000
        # Lo mismo otra vez no es un cambio.
        assert zone.set("ai_account_token_limit", "1000").status_code == 200
        [change, _created] = zone.get("changes")["items"]
        h.register_and_verify("ana@example.com")
        h.log_in("ana@example.com")
        assert h.client.get("/api/usage").json()["limit_tokens"] == 1000

    assert (change["setting"], change["old_value"], change["new_value"]) == (
        "ai_account_token_limit",
        "2000000",
        "1000",
    )
    assert (change["admin_email"], change["subject_id"]) == (ADMIN_EMAIL, None)


@pytest.mark.req("RF-SA-03")
@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("grace_days", "6"),
        ("read_only_days", "366"),
        ("ai_global_token_limit", "0"),
        ("effort_chat", "adaptive"),
        ("registration_open", "si"),
        ("grace_days", None),
        ("no_existe", "1"),
        ("allowed_models", "{}"),
    ],
)
def test_un_valor_que_no_vale_se_rechaza_sin_registrar_nada(setting, value):
    with harness() as h:
        zone = Zone(h).enter()
        before = h.memory_uow.state.platform_settings[1]
        assert zone.set(setting, value).status_code == 422
        assert h.memory_uow.state.platform_settings[1] == before
        assert len(h.memory_uow.state.platform_changes) == 1


@pytest.mark.req("RN-13", "RF-SA-07")
def test_abrir_el_registro_pide_el_codigo_y_los_pendientes_legales_y_cerrarlo_no():
    with harness() as h:
        zone = Zone(h).enter()
        assert zone.set("registration_open", "false").status_code == 200
        assert h.client.get("/api/auth/registration").json() == {"open": False}

        without_code = zone.set("registration_open", "true", legal_closed=True)
        assert without_code.json()["type"] == "/problemas/codigo-de-confirmacion-incorrecto"
        code = zone.code()
        without_legal = zone.set("registration_open", "true", code=code)
        assert without_legal.json()["type"] == "/problemas/pendientes-legales-sin-confirmar"
        assert h.client.get("/api/auth/registration").json() == {"open": False}

        # El mismo código: lo que se rechaza por otra cosa no lo gasta.
        opened = zone.set("registration_open", "true", code=code, legal_closed=True)
        assert opened.json()["registration_open"] is True
        assert h.client.get("/api/auth/registration").json() == {"open": True}


@pytest.mark.req("RF-SA-08")
def test_la_direccion_de_soporte_pide_el_codigo_para_ponerla_y_para_quitarla():
    with harness() as h:
        zone = Zone(h).enter()
        address = "soporte@example.com"
        assert zone.set("support_email", address).status_code == 422
        assert zone.set("support_email", "no-es", code=zone.code()).status_code == 422
        done = zone.set("support_email", address, code=zone.code())
        assert done.json()["support_email"] == address
        assert zone.set("support_email", None).status_code == 422
        assert zone.set("support_email", None, code=zone.code()).json()["support_email"] is None


@pytest.mark.owasp("A07")
def test_los_codigos_de_confirmacion_tambien_tienen_limite():
    with harness() as h:
        zone = Zone(h).enter()
        answers = [zone.set("support_email", "a@example.com", code="000000") for _ in range(8)]
        assert answers[0].status_code == 422
        assert answers[-1].status_code == 429
        assert int(answers[-1].headers["retry-after"]) > 0
        # Ni con el bueno, hasta que pase la espera; el resto de la zona sigue.
        code = zone.code()
        assert zone.set("support_email", "a@example.com", code=code).status_code == 429
        assert zone.set("grace_days", "20").status_code == 200


# ------------------------------------------------------------ cuentas


@pytest.mark.req("RF-SA-04", "RN-13")
def test_una_cuenta_de_cortesia_entra_con_el_registro_cerrado_y_no_se_repite():
    with harness() as h:
        zone = Zone(h).enter()
        zone.set("registration_open", "false")
        body = {"email": "Cortesia@Example.com", "password": STRONG_PASSWORD}
        assert zone.call("POST", "accounts", {**body, "code": zone.code()}).status_code == 201
        repeated = zone.call("POST", "accounts", {**body, "code": zone.code()})
        assert repeated.json()["type"] == "/problemas/email-ya-registrado"
        [account] = zone.get("accounts")["items"]
        assert (account["email"], account["kind"]) == ("cortesia@example.com", "courtesy")
        assert h.log_in("cortesia@example.com").status_code == 204


@pytest.mark.req("RF-SA-04")
def test_crear_una_cuenta_de_cortesia_pide_el_codigo_y_lo_mal_escrito_no_lo_gasta():
    """S10-53: con una sesión robada no se crean cuentas que gasten IA."""
    with harness() as h:
        zone = Zone(h).enter()
        body = {"email": "cortesia@example.com", "password": STRONG_PASSWORD}
        assert zone.call("POST", "accounts", body).status_code == 422
        wrong = zone.call("POST", "accounts", {**body, "code": "000000"})
        assert wrong.json()["type"] == "/problemas/codigo-de-confirmacion-incorrecto"
        code = zone.code()
        weak = zone.call("POST", "accounts", {**body, "password": "corta", "code": code})
        assert weak.json()["type"] == "/problemas/contrasena-debil"
        bad = zone.call("POST", "accounts", {**body, "email": "no-es", "code": code})
        assert bad.json()["type"] == "/problemas/email-no-valido"
        assert zone.get("accounts")["items"] == []
        assert zone.call("POST", "accounts", {**body, "code": code}).status_code == 201


@pytest.mark.req("RF-SA-07", "RN-13")
def test_un_email_habilitado_se_registra_con_el_registro_cerrado():
    with harness() as h:
        zone = Zone(h).enter()
        zone.set("registration_open", "false")
        created = zone.call("POST", "allowed-emails", {"email": "Ana@Example.com"})
        again = zone.call("POST", "allowed-emails", {"email": "ana@example.com"})
        assert (created.status_code, again.json()) == (201, created.json())
        h.register_and_verify("ana@example.com")

        [allowed] = zone.get("allowed-emails")["items"]
        assert allowed["email"] == "ana@example.com"
        path = f"allowed-emails/{allowed['id']}"
        assert zone.call("DELETE", path).status_code == 204
        assert zone.call("DELETE", path).status_code == 404
        # El registro de cambios no guarda el email, solo el id de su fila (ADR-039).
        changes = zone.get("changes")["items"]
    listed = [c for c in changes if c["action"].startswith("email_")]
    assert [c["subject_id"] for c in listed] == [allowed["id"]] * 2
    assert all((c["old_value"], c["new_value"]) == (None, None) for c in listed)


@pytest.mark.req("RF-SA-03", "RF-SA-05")
def test_el_gasto_de_cada_cuenta_con_el_de_su_demostracion_y_el_precio_de_cada_modelo():
    with harness() as h:
        accounts = _register(h, "ana@example.com", "luis@example.com")
        ana = accounts["ana@example.com"]
        demo = asyncio.run(add_demo_space(h.uow_factory, ana))
        zone = Zone(h).enter()
        zone.activate("modelo-1")
        _spend(h, ana, "modelo-1", TokenCount(input_tokens=1_000_000))
        _spend(h, demo, "modelo-1", TokenCount(output_tokens=100_000))
        _spend(h, ana, "modelo-sin-precio", TokenCount(input_tokens=500))
        _spend(h, ana, "modelo-1", TokenCount(input_tokens=9), at=START - timedelta(days=40))

        items = {item["email"]: item for item in zone.get("accounts")["items"]}
        overview = zone.get("overview")
        assert set(items) == {"ana@example.com", "luis@example.com"}
        # 1 M de entrada a 4 $ y 100.000 de salida a 20 $/M; la salida pesa 5.
        assert items["ana@example.com"]["cost"] == {
            "tokens": 1_500_500,
            "dollars": "6.00",
            "percent_used": 75,
            "models_without_price": ["modelo-sin-precio"],
        }
        assert items["luis@example.com"]["cost"]["dollars"] == "0.00"
        assert overview["cost"]["dollars"] == "6.00"
        assert (overview["standard_accounts"], overview["courtesy_accounts"]) == (2, 0)

        path = f"accounts/{ana}/ai-limit"
        assert zone.call("PUT", path, {"tokens": 1_000}).status_code == 204
        [found] = zone.get("accounts?search=ANA")["items"]
        assert (found["limit_tokens"], found["has_own_limit"]) == (1_000, True)
        assert zone.call("PUT", path, {"tokens": None, "code": zone.code()}).status_code == 204
        [found] = zone.get("accounts?search=ana")["items"]
        assert (found["limit_tokens"], found["has_own_limit"]) == (2_000_000, False)
        for unknown in (demo, uuid4()):
            response = zone.call("PUT", f"accounts/{unknown}/ai-limit", {"tokens": 5})
            assert response.json()["type"] == "/problemas/no-existe-en-la-plataforma"


@pytest.mark.req("RF-SA-03")
@pytest.mark.owasp("A07")
@pytest.mark.parametrize("setting", ["ai_account_token_limit", "ai_global_token_limit"])
def test_subir_un_limite_de_la_plataforma_pide_el_codigo_y_bajarlo_no(setting):
    with harness() as h:
        zone = Zone(h).enter()
        assert zone.set(setting, "1000").status_code == 200
        for code in ({}, {"code": "000000"}):
            refused = zone.set(setting, "1001", **code)
            assert refused.json()["type"] == "/problemas/codigo-de-confirmacion-incorrecto"
            assert zone.get("settings")[setting] == 1000
        assert zone.set(setting, "1001", code=zone.code()).json()[setting] == 1001


@pytest.mark.req("RF-SA-03")
@pytest.mark.owasp("A07")
def test_subir_el_limite_de_una_cuenta_pide_el_codigo_y_bajarlo_no():
    with harness() as h:
        h.register_and_verify("ana@example.com")
        zone = Zone(h).enter()
        [account] = zone.get("accounts")["items"]
        path = f"accounts/{account['id']}/ai-limit"

        def limit() -> int:
            tokens: int = zone.get("accounts")["items"][0]["limit_tokens"]
            return tokens

        refused = zone.call("PUT", path, {"tokens": 2_000_001})
        assert refused.json()["type"] == "/problemas/codigo-de-confirmacion-incorrecto"
        assert limit() == 2_000_000
        assert zone.call("PUT", path, {"tokens": 500}).status_code == 204
        # Volver al de la plataforma también es subirlo.
        assert zone.call("PUT", path, {"tokens": None}).status_code == 422
        assert limit() == 500
        body = {"tokens": 3_000_000, "code": zone.code()}
        assert zone.call("PUT", path, body).status_code == 204
        assert limit() == 3_000_000


@pytest.mark.req("RF-SA-05", "RF-SA-06")
def test_las_cuentas_y_los_cambios_van_por_paginas():
    with harness() as h:
        zone = Zone(h).enter()
        for days in range(7, 60):
            zone.set("grace_days", str(days))
        first = zone.get("changes")
        second = zone.get(f"changes?cursor={first['next_cursor']}")
        assert (len(first["items"]), second["next_cursor"]) == (50, None)
        ids = [change["id"] for change in [*first["items"], *second["items"]]]
        assert len(ids) == len(set(ids)) == 54
        for listing in ("changes", "accounts"):
            wrong = zone.call("GET", f"{listing}?cursor=nada")
            assert wrong.json()["type"] == "/problemas/cursor-no-valido"


# Lo que la zona publica de una cuenta. Añadir un campo aquí es una decisión de revisión.
_ACCOUNT_FIELDS = {"id", "email", "kind", "created_at", "limit_tokens", "has_own_limit", "cost"}
_BUSINESS = {"customer", "invoice", "quote", "document", "message", "professional", "purchase"}


@pytest.mark.req("RF-SA-05")
@pytest.mark.owasp("A01")
def test_ninguna_ruta_devuelve_datos_de_negocio():
    schemas = platform_openapi()["components"]["schemas"]
    assert set(schemas["PlatformAccountOut"]["properties"]) == _ACCOUNT_FIELDS
    names = {name for schema in schemas.values() for name in schema.get("properties", {})}
    assert not [name for name in names if any(word in name for word in _BUSINESS)]

    with harness() as h:
        _register(h, "ana@example.com")
        zone = Zone(h).enter()
        texts = "".join(
            zone.call("GET", path).text
            for path in ("session", "overview", "settings", "accounts", "changes")
        )
    assert ADMIN_SECRET not in texts
    assert "argon2" not in texts


@pytest.mark.req("RF-SA-02")
def test_avisa_de_un_opus_nuevo_sin_activarlo():
    with harness() as h:
        zone = Zone(h).enter()
        zone.activate("claude-opus-de-prueba-1")
        h.memory_uow.set_platform(
            newest_opus="claude-opus-de-prueba-2", newest_opus_released_at=START
        )
        settings = zone.get("settings")
        assert settings["opus_to_review"] == "claude-opus-de-prueba-2"
        assert settings["claude_model"] == "claude-opus-de-prueba-1"
        assert zone.get("overview")["opus_to_review"] == "claude-opus-de-prueba-2"

        zone.activate("claude-opus-de-prueba-2")
        assert zone.get("settings")["opus_to_review"] is None
        assert zone.get("settings")["previous_claude_model"] == "claude-opus-de-prueba-1"


@pytest.mark.req("RF-SA-06")
def test_el_alta_del_superadministrador_queda_apuntada_por_el_servidor():
    with harness() as h:
        zone = Zone(h).enter()
        [created] = zone.get("changes")["items"]
        [admin_id] = h.memory_uow.state.platform_admins
        assert UUID(created["subject_id"]) == admin_id
        assert (created["action"], created["admin_email"]) == ("admin_created", None)


@pytest.mark.req("RF-SA-08")
def test_la_direccion_de_soporte_se_ve_sin_entrar_y_va_en_los_emails():
    with harness() as h:
        assert h.client.get("/api/auth/support").json() == {"email": None}
        zone = Zone(h).enter()
        zone.set("support_email", "ayuda@example.com", code=zone.code())
        h.client.cookies.clear()
        assert h.client.get("/api/auth/support").json() == {"email": "ayuda@example.com"}

        h.register_and_verify("ana@example.com")
        h.post("/api/auth/request-password-reset", {"email": "ana@example.com"})
        h.deliver_emails()
        assert {str(email.support) for email in h.email.sent} == {"ayuda@example.com"}
        assert len(h.email.sent) == 2
