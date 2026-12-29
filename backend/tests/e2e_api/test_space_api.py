"""Entrar y salir de la demostración por la API (D1, E1, ``docs/08`` §6, S3-09).

El espacio es un dato de la sesión. La cabecera de cada escritura solo se
compara: una pestaña que cree estar en otro espacio recibe un 409 y no escribe.
"""

import asyncio
from dataclasses import replace
from typing import Any
from uuid import uuid4

import pytest

from kapataz.application.errors import AccountInUseError
from kapataz.domain.accounts.model import AccountSpace, AuthenticatedUser, TenantId, demo_tenant_id
from tests.demo_support import add_demo_space, enter_demo
from tests.documents_api_support import log_in, pdf_bytes, switch_to
from tests.fakes.memory_uow import MemoryAccounts
from tests.support import Harness, harness

pytestmark = pytest.mark.req("RF-CF-04")

EMAIL = "ana@example.com"
SWITCH = "/api/auth/space"


def _me(h: Harness) -> dict[str, Any]:
    me: dict[str, Any] = h.client.get("/api/auth/me").json()
    return me


def _customers(h: Harness) -> list[str]:
    return [item["name"] for item in h.client.get("/api/customers").json()["items"]]


def _assert_problem(response: Any, status: int, slug: str) -> None:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["type"] == f"/problemas/{slug}"


@pytest.mark.req("RN-13")
@pytest.mark.req("RN-10")
def test_entrar_y_salir_cambia_la_cuenta_de_trabajo_y_no_mezcla_datos():
    with harness() as h:
        account = log_in(h, EMAIL)
        before = _me(h)
        h.post("/api/customers", {"name": "Cliente Real"})
        demo_id = enter_demo(h, account)
        inside = _me(h)
        h.post("/api/customers", {"name": "Cliente Inventado"})
        seen_inside = _customers(h)
        left = h.put(SWITCH, {"space": "own"})
        h.space = "own"
        seen_outside = _customers(h)

    assert (before["space"], before["demo_available"], before["can_issue"]) == ("own", False, False)
    assert (inside["space"], inside["demo_available"], inside["can_issue"]) == ("demo", True, True)
    assert (inside["tenant_id"], inside["user_id"]) == (str(demo_id), before["user_id"])
    assert seen_inside == ["Cliente Inventado"]
    # Al volver, la emisión sigue cerrada: hay pendientes legales (ADR-012).
    assert left.json() == {**before, "demo_available": True}
    assert seen_outside == ["Cliente Real"]


def test_sin_datos_de_ejemplo_no_se_entra():
    with harness() as h:
        log_in(h, EMAIL)
        response = h.put(SWITCH, {"space": "demo"})
        after = _me(h)

    _assert_problem(response, 404, "demostracion-no-disponible")
    assert after["space"] == "own"


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_no_se_acepta_el_id_de_ninguna_cuenta():
    with harness() as h:
        other = log_in(h, "otra@example.com")
        asyncio.run(add_demo_space(h.uow_factory, other))
        switch_to(h, EMAIL)
        with_id = h.put(SWITCH, {"space": "demo", "tenant_id": str(demo_tenant_id(other))})
        # La demostración de la otra cuenta existe; la mía, no.
        mine = h.put(SWITCH, {"space": "demo"})
        as_header = h.client.get("/api/auth/me", headers={"X-Kapataz-Space": str(other)})
        unknown = h.put(SWITCH, {"space": "otro"})

    assert with_id.status_code == 422
    _assert_problem(mine, 404, "demostracion-no-disponible")
    assert as_header.json()["space"] == "own"
    assert unknown.status_code == 422


@pytest.mark.req("RF-AC-01")
@pytest.mark.owasp("A07")
def test_cambiar_de_espacio_exige_sesion_y_csrf():
    with harness() as h:
        without_session = h.put(SWITCH, {"space": "own"})
        log_in(h, EMAIL)
        without_csrf = h.client.put(SWITCH, json={"space": "own"})

    _assert_problem(without_session, 401, "no-autenticado")
    _assert_problem(without_csrf, 403, "csrf-no-valido")


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
@pytest.mark.parametrize("stale", [None, "own", "cualquier-cosa"])
def test_una_pestana_que_cree_estar_en_su_cuenta_no_escribe_en_la_demostracion(stale):
    with harness() as h:
        account = log_in(h, EMAIL)
        enter_demo(h, account)
        h.space = stale
        responses = [
            h.post("/api/customers", {"name": "Cliente Real"}),
            h.put(f"/api/customers/{uuid4()}", {"name": "X"}),
            h.upload(("Factura.pdf", pdf_bytes())),
            h.post("/api/chat", {"message": "hola"}),
            h.client.delete(f"/api/documents/{uuid4()}", headers=h.write_headers()),
        ]
        read = h.client.get("/api/customers")
        h.space = "demo"
        customers, documents = _customers(h), h.client.get("/api/documents").json()["items"]

    for response in responses:
        _assert_problem(response, 409, "espacio-cambiado")
    assert read.status_code == 200
    assert (customers, documents) == ([], [])


@pytest.mark.req("RN-10")
@pytest.mark.req("RN-F-02")
def test_vaciarla_vuelve_a_la_cuenta_y_no_toca_sus_datos():
    with harness() as h:
        account = log_in(h, EMAIL)
        h.post("/api/customers", {"name": "Cliente Real"})
        before = _me(h)
        demo_id = enter_demo(h, account)
        h.post("/api/customers", {"name": "Cliente Inventado"})
        # No hace falta la suscripción activa: no crea nada.
        h.subscriptions.deactivate(account)
        emptied = h.client.delete(SWITCH, headers=h.write_headers())
        h.space = "own"
        customers = _customers(h)
        again = h.client.delete(SWITCH, headers=h.write_headers())
        enter = h.put(SWITCH, {"space": "demo"})
        tenants = set(h.memory_uow.state.tenants)

    assert emptied.status_code == 200, emptied.text
    assert emptied.json() == before
    assert customers == ["Cliente Real"]
    _assert_problem(again, 404, "demostracion-no-disponible")
    _assert_problem(enter, 404, "demostracion-no-disponible")
    assert demo_id not in tenants


def test_si_se_sigue_escribiendo_en_ella_pide_repetirlo(monkeypatch):
    async def always_in_use(self: MemoryAccounts, tenant_id: TenantId) -> None:
        raise AccountInUseError

    with harness() as h:
        enter_demo(h, log_in(h, EMAIL))
        monkeypatch.setattr(MemoryAccounts, "delete_account_data", always_in_use)
        response = h.client.delete(SWITCH, headers=h.write_headers())
        after = _me(h)

    _assert_problem(response, 409, "demostracion-en-uso")
    assert after["space"] == "demo"


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_vaciar_exige_sesion_y_csrf_y_nunca_toca_la_de_otra_cuenta():
    with harness() as h:
        without_session = h.client.delete(SWITCH, headers=h.write_headers())
        other = log_in(h, "otra@example.com")
        other_demo = asyncio.run(add_demo_space(h.uow_factory, other))
        switch_to(h, EMAIL)
        without_csrf = h.client.delete(SWITCH)
        with_id = h.client.request(
            "DELETE",
            f"{SWITCH}?tenant_id={other_demo}",
            json={"tenant_id": str(other_demo)},
            headers=h.write_headers(),
        )
        tenants = set(h.memory_uow.state.tenants)

    _assert_problem(without_session, 401, "no-autenticado")
    _assert_problem(without_csrf, 403, "csrf-no-valido")
    _assert_problem(with_id, 404, "demostracion-no-disponible")
    assert other_demo in tenants


@pytest.mark.req("RN-13")
def test_una_pestana_que_cree_estar_en_la_demostracion_no_escribe_en_la_cuenta():
    with harness() as h:
        account = log_in(h, EMAIL)
        enter_demo(h, account)
        # Otra pestaña sale de la demostración.
        assert h.put(SWITCH, {"space": "own"}).status_code == 200
        stale = h.post("/api/customers", {"name": "Cliente Inventado"})
        # Cambiar de espacio no se compara: la pestaña vieja puede volver a entrar.
        back = h.put(SWITCH, {"space": "demo"})
        h.put(SWITCH, {"space": "own"})
        h.space = "own"
        customers = _customers(h)

    _assert_problem(stale, 409, "espacio-cambiado")
    assert back.json()["space"] == "demo"
    assert customers == []


def test_cada_inicio_de_sesion_empieza_en_la_cuenta():
    with harness() as h:
        account = log_in(h, EMAIL)
        enter_demo(h, account)
        assert h.log_in(EMAIL).status_code == 204
        after = _me(h)

    assert (after["space"], after["tenant_id"]) == ("own", str(account))


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_si_el_espacio_deja_de_ser_de_la_cuenta_la_sesion_vuelve_a_la_suya():
    """S3-09: el padre se comprueba en cada petición, no solo al entrar."""
    with harness() as h:
        account = log_in(h, EMAIL)
        demo_id = enter_demo(h, account)
        tenants = h.memory_uow.state.tenants
        tenants[demo_id] = replace(tenants[demo_id], parent_tenant_id=TenantId(uuid4()))
        after = _me(h)
        write = h.post("/api/customers", {"name": "Cliente Inventado"})
        h.space = "own"
        customers = _customers(h)

    assert (after["space"], after["tenant_id"]) == ("own", str(account))
    assert after["demo_available"] is False
    _assert_problem(write, 409, "espacio-cambiado")
    assert customers == []


@pytest.mark.req("RN-12")
def test_en_la_demostracion_manda_la_suscripcion_de_la_cuenta():
    with harness() as h:
        account = log_in(h, EMAIL)
        demo_id = enter_demo(h, account)
        # El espacio no tiene suscripción propia: la suya no cuenta.
        h.subscriptions.deactivate(demo_id)
        active = h.post("/api/customers", {"name": "Cliente Inventado"})
        h.subscriptions.deactivate(account)
        inactive = h.post("/api/customers", {"name": "Otro"})

    assert active.status_code == 201, active.text
    _assert_problem(inactive, 403, "suscripcion-inactiva")


@pytest.mark.req("RF-IN-01")
@pytest.mark.owasp("A01")
def test_si_el_espacio_cambia_mientras_la_subida_espera_no_se_importa(monkeypatch):
    """Como S4-19: la ruta vuelve a comparar con el cuerpo ya leído."""
    with harness() as h:
        account = log_in(h, EMAIL)
        asyncio.run(add_demo_space(h.uow_factory, account))
        authenticate = h.app.state.services.authenticate_session
        real_authenticate = authenticate.execute

        async def switched_while_waiting(token: str | None) -> AuthenticatedUser:
            user = await real_authenticate(token)
            async with h.uow_factory() as uow:
                await uow.accounts.set_session_space(user.session_id, AccountSpace.DEMO)
                await uow.commit()
            return user

        monkeypatch.setattr(authenticate, "execute", switched_while_waiting)
        response = h.upload(("Factura.pdf", pdf_bytes()))
        stored = dict(h.memory_uow.state.documents)

    _assert_problem(response, 409, "espacio-cambiado")
    assert stored == {}
