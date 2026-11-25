"""GET /api/documents/events: progreso de la ingesta por SSE (ADR-026, RN-10).

Con los avisos en memoria: la prueba publica el aviso y lee el flujo. Contra
PostgreSQL y su ``NOTIFY``, en ``tests/integration/documents/test_api_ingesta.py``.
"""

import json
from uuid import UUID

import pytest

from kapataz.domain.documents.ids import SourceDocumentId
from tests.documents_api_support import log_in, process, switch_to, upload_one
from tests.support import harness

EMAIL = "progreso@ejemplo.es"
OTHER_EMAIL = "progreso-otra@ejemplo.es"


def _events(lines, count):
    """Los ``count`` siguientes eventos (nombre, datos) y latidos (``ping``) del flujo."""
    found: list[tuple[str, object]] = []
    block: dict[str, str] = {}
    for line in lines:
        if line.startswith(":"):
            found.append(("ping", None))
        elif line == "":
            if "event" in block:
                found.append((block["event"], json.loads(block["data"])))
            block = {}
        else:
            name, _, value = line.partition(": ")
            block[name] = value
        if len(found) == count:
            return found
    return found


@pytest.mark.req("RF-IN-01")
@pytest.mark.req("RN-10")
def test_el_flujo_avisa_de_los_documentos_de_la_cuenta_con_solo_su_estado():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = upload_one(h, "Factura Construcciones Ruiz.pdf")
        with h.client.stream("GET", "/api/documents/events") as response:
            lines = response.iter_lines()
            [ready] = _events(lines, 1)
            process(h, tenant_id, document_id)
            h.document_changes.publish(tenant_id, SourceDocumentId(UUID(document_id)))
            [event] = _events(lines, 1)
            headers = response.headers

    assert headers["content-type"].startswith("text/event-stream")
    assert headers["cache-control"] == "no-cache"
    assert headers["x-accel-buffering"] == "no"
    assert ready == ("ready", {})
    assert event == (
        "document",
        {
            "id": document_id,
            "status": "ready",
            "kind": "factura",
            "discarded_as": None,
            "failure": None,
        },
    )


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_un_aviso_de_un_documento_ajeno_no_llega_aunque_se_cuele_en_la_suscripcion():
    # El reparto por cuenta es la primera barrera; la segunda es releer con RLS:
    # aunque el aviso de otra cuenta llegara a esta suscripción, no sale nada.
    with harness() as h:
        other_tenant = log_in(h, OTHER_EMAIL)
        foreign_id = upload_one(h)
        process(h, other_tenant, foreign_id)
        tenant_id = switch_to(h, EMAIL)
        own_id = upload_one(h)
        with h.client.stream("GET", "/api/documents/events") as response:
            lines = response.iter_lines()
            _events(lines, 1)
            h.document_changes.publish(tenant_id, SourceDocumentId(UUID(foreign_id)))
            h.document_changes.publish(tenant_id, SourceDocumentId(UUID(own_id)))
            [event] = _events(lines, 1)

    assert event[0] == "document"
    assert event[1]["id"] == own_id
    assert foreign_id not in json.dumps(event)


@pytest.mark.req("RF-IN-01")
def test_si_se_pierden_avisos_pide_releer_el_listado():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        with h.client.stream("GET", "/api/documents/events") as response:
            lines = response.iter_lines()
            _events(lines, 1)
            h.document_changes.publish(tenant_id, None)
            [event] = _events(lines, 1)

    assert event == ("resync", {})


@pytest.mark.req("RN-10")
def test_la_suscripcion_es_la_de_la_cuenta_de_la_sesion_y_se_suelta_al_cerrar():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        with h.client.stream("GET", "/api/documents/events") as response:
            # Se guarda el iterador: si se suelta, httpx cierra la respuesta.
            lines = response.iter_lines()
            _events(lines, 1)
            during = h.document_changes.subscribers(tenant_id)

    assert h.document_changes.subscribed == [tenant_id]
    assert during == 1
    assert h.document_changes.subscribers(tenant_id) == 0
