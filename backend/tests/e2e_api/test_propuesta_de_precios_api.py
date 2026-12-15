"""Precio propuesto en el editor y sugerencias del catálogo por la API (ADR-023, RN-06, RN-07, D9).

Con el doble en memoria: las muestras del histórico están guionizadas (el
doble devuelve las mismas para cualquier concepto); lo que se busca en
PostgreSQL, y el aislamiento entre cuentas de esas búsquedas, se prueba en
``tests/integration/queries/test_propuesta_de_precios_sql.py``. Aquí, que la
API calcula la cifra en el servidor y que la pantalla no puede ponerla.
Reloj congelado el 12/11/2026.
"""

from datetime import date, timedelta
from typing import Any
from uuid import UUID

import pytest

from kapataz.application.ports.billing_queries import BillingQueryTimeoutError, PriceSample
from kapataz.domain.accounts.model import TenantId
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.price_support import price_sample
from tests.support import Harness, harness

EMAIL = "ana@example.com"
OTHER_EMAIL = "otra@example.com"
TODAY = date(2026, 11, 12)

# El escenario del criterio de terminado: «punto de luz» en 12 facturas, mediana 45,00.
TWELVE = [
    *("40.00", "42.00", "43.00", "44.00", "45.00", "45.00"),
    *("45.00", "46.00", "47.00", "48.00", "50.00", "52.00"),
]


def _logged_in(h: Harness, email: str = EMAIL) -> TenantId:
    h.register_and_verify(email)
    assert h.log_in(email).status_code == 204
    return TenantId(UUID(h.client.get("/api/auth/me").json()["tenant_id"]))


def _samples(amounts: list[str], *, unit: str | None = "ud") -> tuple[PriceSample, ...]:
    return tuple(
        price_sample("Punto de luz", amount, issued=TODAY - timedelta(days=day), unit=unit)
        for day, amount in enumerate(amounts)
    )


def _script(h: Harness, samples: tuple[PriceSample, ...]) -> None:
    factory = h.uow_factory
    assert isinstance(factory, MemoryUnitOfWorkFactory)
    factory.billing_queries.samples = samples
    factory.billing_queries.lines = samples


def _proposal(h: Harness, **params: str) -> dict[str, Any]:
    response = h.client.get("/api/prices/proposal", params={"concept": "Punto de luz", **params})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _item(h: Harness, concept: str = "Punto de luz", unit: str = "ud") -> dict[str, Any]:
    response = h.post(
        "/api/catalog-items", {"concept": concept, "unit": unit, "reference_price": "50.00"}
    )
    assert response.status_code == 201, response.text
    item: dict[str, Any] = response.json()
    return item


def _quote(h: Harness, lines: list[dict[str, Any]]) -> dict[str, Any]:
    customer = h.post("/api/customers", {"name": "Ana Gil"}).json()["id"]
    response = h.post("/api/quotes", {"customer_id": customer, "lines": lines})
    assert response.status_code == 201, response.text
    quote: dict[str, Any] = response.json()
    return quote


def _line(**overrides: Any) -> dict[str, Any]:
    return {"description": "Punto de luz", "quantity": "3", "unit": "ud", **overrides}


def _problem(response: Any, status: int, slug: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["type"] == f"/problemas/{slug}"


# ------------------------------------------------------------------ propuesta


@pytest.mark.req("RN-06")
@pytest.mark.req("RN-07")
def test_la_propuesta_de_doce_facturas_es_la_mediana_con_su_rango_y_muestras():
    with harness() as h:
        _logged_in(h)
        _script(h, _samples(TWELVE))
        proposal = _proposal(h, unit="ud")

    assert proposal == {
        "unit_price": "45.00",
        "price_source": {
            "kind": "history_median",
            "sample_count": 12,
            "min": "40.00",
            "max": "52.00",
            "excluded_count": 0,
            "reference_id": None,
            "reference_kind": None,
            "reference_number": None,
        },
        "usual": {
            "median": "45.00",
            "min": "40.00",
            "max": "52.00",
            "sample_count": 12,
            "excluded_count": 0,
            "reliable": True,
        },
        "considered_samples": 12,
        "needs_more_samples": False,
        "unit_mismatch": [],
    }


@pytest.mark.req("RN-06")
def test_el_catalogo_gana_a_la_mediana_y_se_encuentra_por_su_nombre():
    with harness() as h:
        _logged_in(h)
        _script(h, _samples(TWELVE))
        item = _item(h, "PUNTO DE LUZ", "Uds.")
        by_name = _proposal(h, unit="ud")
        chosen = _proposal(h, catalog_item_id=item["id"], concept="Luz del pasillo")
        other_unit = _proposal(h, unit="m")

    assert by_name["unit_price"] == "50.00"
    assert by_name["price_source"]["kind"] == "catalog"
    assert by_name["price_source"]["reference_id"] == item["id"]
    # La mediana se enseña aunque no gane.
    assert by_name["usual"]["median"] == "45.00"
    assert chosen["price_source"]["reference_id"] == item["id"]
    # Un precio por unidad no vale para una línea por metro: se dice y no hay muestras en metros.
    assert other_unit["unit_mismatch"] == ["catalog"]
    assert other_unit["price_source"]["kind"] == "none"


@pytest.mark.req("RN-07")
def test_con_dos_muestras_no_hay_precio_y_se_dice_cuantas_hay():
    with harness() as h:
        _logged_in(h)
        _script(h, _samples(["45.00", "47.00"]))
        proposal = _proposal(h)

    assert proposal["unit_price"] is None
    assert proposal["price_source"]["kind"] == "none"
    assert proposal["needs_more_samples"]
    assert (proposal["usual"]["sample_count"], proposal["usual"]["reliable"]) == (2, False)


@pytest.mark.req("RN-10")
def test_un_concepto_del_catalogo_de_otra_cuenta_es_422():
    with harness() as h:
        _logged_in(h, OTHER_EMAIL)
        foreign = _item(h)
        h.post("/api/auth/logout")
        _logged_in(h)
        response = h.client.get(
            "/api/prices/proposal", params={"concept": "Punto", "catalog_item_id": foreign["id"]}
        )
        # Y por el nombre tampoco se encuentra: la propuesta sale sin precio.
        by_name = _proposal(h)

    _problem(response, 422, "concepto-de-linea-no-encontrado")
    assert by_name["price_source"]["kind"] == "none"


@pytest.mark.req("RN-07")
def test_la_propuesta_valida_el_concepto_y_la_unidad():
    with harness() as h:
        _logged_in(h)
        empty = h.client.get("/api/prices/proposal", params={"concept": "  "})
        unit = h.client.get("/api/prices/proposal", params={"concept": "Punto", "unit": " ud"})
        usual_unit = h.client.get("/api/prices/usual", params={"concept": "Punto", "unit": "ud "})

    assert empty.status_code == 422
    _problem(unit, 422, "unidad-no-valida")
    _problem(usual_unit, 422, "unidad-no-valida")


# ------------------------------------------------------------------ usar la propuesta al guardar


@pytest.mark.req("RN-06")
@pytest.mark.req("RF-PR-02")
def test_una_linea_que_pide_la_propuesta_guarda_la_mediana_que_calcula_el_servidor():
    with harness() as h:
        _logged_in(h)
        _script(h, _samples(TWELVE))
        quote = _quote(h, [_line(use_proposal=True)])
        line = quote["current_version"]["lines"][0]
        # Se cambia a mano y después se vuelve a pedir la propuesta.
        manual = h.put(
            f"/api/quotes/{quote['id']}/draft",
            {
                "lock_version": quote["lock_version"],
                "lines": [_line(id=line["id"], unit_price="60.00")],
            },
        ).json()
        back = h.put(
            f"/api/quotes/{quote['id']}/draft",
            {
                "lock_version": manual["lock_version"],
                "lines": [_line(id=line["id"], use_proposal=True)],
            },
        ).json()

    assert (line["unit_price"], line["amount"]) == ("45.00", "135.00")
    assert line["price_source"]["kind"] == "history_median"
    assert (line["price_source"]["sample_count"], line["price_source"]["min"]) == (12, "40.00")
    changed = manual["current_version"]["lines"][0]
    assert changed["price_source"]["kind"] == "manual"
    assert changed["replaced_proposal"]["price_source"]["kind"] == "history_median"
    again = back["current_version"]["lines"][0]
    assert again["id"] == line["id"]
    assert (again["unit_price"], again["replaced_proposal"]) == ("45.00", None)
    assert again["price_source"] == line["price_source"]


@pytest.mark.req("RN-06")
@pytest.mark.req("RN-07")
def test_sin_muestras_suficientes_la_linea_que_pide_la_propuesta_queda_sin_precio():
    with harness() as h:
        _logged_in(h)
        _script(h, _samples(["45.00", "47.00"]))
        quote = _quote(h, [_line(use_proposal=True)])

    line = quote["current_version"]["lines"][0]
    assert (line["unit_price"], line["price_source"]["kind"]) == (None, "none")
    assert quote["current_version"]["totals"]["unpriced_lines"] == 1


@pytest.mark.req("RN-06")
@pytest.mark.owasp("A04")
@pytest.mark.parametrize(
    "line",
    [
        # El precio de una propuesta lo pone el servidor, no la pantalla.
        _line(use_proposal=True, unit_price="45.00"),
        # Ni el origen ni la mediana se aceptan en la petición.
        _line(unit_price="45.00", price_source={"kind": "history_median", "sample_count": 12}),
    ],
)
def test_la_pantalla_no_puede_mandar_la_cifra_de_una_propuesta(line):
    with harness() as h:
        _logged_in(h)
        customer = h.post("/api/customers", {"name": "Ana Gil"}).json()["id"]
        response = h.post("/api/quotes", {"customer_id": customer, "lines": [line]})

    _problem(response, 422, "datos-no-validos")


# ------------------------------------------------------------------ sugerencias


@pytest.mark.req("RF-CF-02")
@pytest.mark.req("RN-07")
def test_las_sugerencias_traen_la_mediana_y_aceptar_crea_el_concepto_con_el_precio_del_servidor():
    with harness() as h:
        _logged_in(h)
        _script(h, _samples(TWELVE))
        suggestions = h.client.get("/api/catalog-items/suggestions").json()["items"]
        accepted = h.post(
            "/api/catalog-items/suggestions/accept", {"concept": "Punto de luz", "unit": "ud"}
        )
        after = h.client.get("/api/catalog-items/suggestions").json()["items"]
        repeated = h.post(
            "/api/catalog-items/suggestions/accept", {"concept": "Punto de luz", "unit": "ud"}
        )

    assert suggestions == [
        {
            "concept": "Punto de luz",
            "unit": "ud",
            "reference_price": "45.00",
            "sample_count": 12,
            "min": "40.00",
            "max": "52.00",
            "excluded_count": 0,
        }
    ]
    assert accepted.status_code == 201, accepted.text
    created = accepted.json()
    assert (created["origin"], created["reference_price"], created["unit"]) == (
        "history",
        "45.00",
        "ud",
    )
    assert after == []
    _problem(repeated, 409, "concepto-repetido")


@pytest.mark.req("RF-CF-02")
@pytest.mark.req("RN-07")
def test_aceptar_sin_muestras_suficientes_es_409_y_no_crea_nada():
    with harness() as h:
        _logged_in(h)
        _script(h, _samples(["45.00", "47.00"]))
        response = h.post(
            "/api/catalog-items/suggestions/accept", {"concept": "Punto de luz", "unit": "ud"}
        )
        catalog = h.client.get("/api/catalog-items").json()["items"]

    _problem(response, 409, "sugerencia-no-disponible")
    assert catalog == []


@pytest.mark.req("RF-CF-02")
@pytest.mark.req("RN-12")
def test_aceptar_una_sugerencia_sin_suscripcion_es_403():
    with harness() as h:
        tenant = _logged_in(h)
        _script(h, _samples(TWELVE))
        h.subscriptions.deactivate(tenant)
        response = h.post(
            "/api/catalog-items/suggestions/accept", {"concept": "Punto de luz", "unit": "ud"}
        )
        # Leer las sugerencias sí se puede.
        listed = h.client.get("/api/catalog-items/suggestions")

    _problem(response, 403, "suscripcion-inactiva")
    assert listed.status_code == 200


@pytest.mark.req("RF-CF-02")
def test_una_sugerencia_descartada_no_vuelve_y_el_concepto_se_puede_anadir_a_mano():
    path = "/api/catalog-items/suggestions/dismiss"
    with harness() as h:
        _logged_in(h)
        _script(h, _samples(TWELVE))
        first = h.post(path, {"concept": "punto de LUZ", "unit": "Ud."})
        again = h.post(path, {"concept": "Punto de luz", "unit": "ud"})
        after = h.client.get("/api/catalog-items/suggestions").json()["items"]
        by_hand = h.post(
            "/api/catalog-items",
            {"concept": "Punto de luz", "unit": "ud", "reference_price": "45.00"},
        )
        empty = h.post(path, {"concept": "..."})
        unit = h.post(path, {"concept": "Punto de luz", "unit": " ud"})

    assert (first.status_code, again.status_code) == (204, 204)
    assert after == []
    assert by_hand.status_code == 201
    _problem(empty, 422, "concepto-no-valido")
    _problem(unit, 422, "unidad-no-valida")


@pytest.mark.req("RF-CF-02")
@pytest.mark.req("RN-12")
def test_descartar_una_sugerencia_sin_suscripcion_es_403():
    with harness() as h:
        tenant = _logged_in(h)
        _script(h, _samples(TWELVE))
        h.subscriptions.deactivate(tenant)
        response = h.post("/api/catalog-items/suggestions/dismiss", {"concept": "Punto de luz"})
        listed = h.client.get("/api/catalog-items/suggestions").json()["items"]

    _problem(response, 403, "suscripcion-inactiva")
    assert len(listed) == 1


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/api/prices/proposal?concept=x"),
        ("get", "/api/catalog-items/suggestions"),
        ("post", "/api/catalog-items/suggestions/accept"),
        ("post", "/api/catalog-items/suggestions/dismiss"),
    ],
)
def test_sin_sesion_responde_401(method, path):
    with harness() as h:
        if method == "get":
            response = h.client.get(path)
        else:
            response = h.post(path, {"concept": "Punto de luz", "unit": "ud"})

    assert response.status_code == 401


@pytest.mark.req("RNF-11")
@pytest.mark.req("RN-06")
def test_si_la_consulta_de_precios_no_termina_responde_503_y_no_guarda_nada(monkeypatch):
    async def too_slow(*_args: object, **_kwargs: object) -> None:
        raise BillingQueryTimeoutError("La consulta no ha terminado a tiempo.")

    with harness() as h:
        _logged_in(h)
        customer = h.post("/api/customers", {"name": "Ana Gil"}).json()["id"]
        factory = h.uow_factory
        assert isinstance(factory, MemoryUnitOfWorkFactory)
        monkeypatch.setattr(type(factory.billing_queries), "price_samples", too_slow)

        line = {"description": "Punto de luz", "quantity": "3", "use_proposal": True}
        created = h.post("/api/quotes", {"customer_id": customer, "lines": [line]})
        proposed = h.client.get("/api/prices/proposal", params={"concept": "Punto de luz"})
        saved = h.client.get("/api/quotes").json()["items"]

    _problem(created, 503, "consulta-sin-tiempo")
    _problem(proposed, 503, "consulta-sin-tiempo")
    assert saved == []
