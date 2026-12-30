"""Los datos de ejemplo que lleva la app y sus PDF (RF-CF-04, ADR-020).

Que están al día con el generador lo mira ``tests/unit/tools/test_demo_export.py``. ``seed_demo``
los pasa al dominio con el mismo código.
"""

import json
import re
from uuid import uuid4

import pytest

from kapataz.application.use_cases.demo_space import DemoPurchase, DemoTrade
from kapataz.domain.accounts.model import TenantId
from kapataz.infrastructure.demo.documents import read_pdf
from kapataz.infrastructure.demo.json_fields import DemoDataError, items, mapping
from kapataz.infrastructure.demo.packaged import PackagedDemoDataset, copy_files, read_data
from tests.support import DEMO_FILES_DIR

pytestmark = pytest.mark.req("RF-CF-04")


@pytest.mark.parametrize("trade", list(DemoTrade))
def test_todo_el_contenido_es_de_la_cuenta_que_lo_pide(trade):
    tenant_id = TenantId(uuid4())

    content = PackagedDemoDataset(DEMO_FILES_DIR).content(trade, tenant_id)

    billing = content.billing
    owners = {content.professional.tenant_id}
    owners |= {customer.tenant_id for customer in content.customers}
    owners |= {item.tenant_id for item in content.catalog}
    owners |= {quote.tenant_id for quote in (*content.quotes, *billing.quotes_to_send)}
    owners |= {item.draft.tenant_id for item in billing.invoices}
    assert owners == {tenant_id}
    # Por fecha, que es el orden en que se numeran (RN-F-01).
    dates = [item.draft.created_at for item in billing.invoices]
    assert len(dates) == 4
    assert dates == sorted(dates)
    names = [document.filename for document in content.history]
    assert len(names) == len(set(names))
    offers = [d for d in content.history if d.filename.startswith("oferta-")]
    assert len(offers) == 4
    assert all(isinstance(d.outcome, DemoPurchase) for d in offers)


@pytest.mark.req("RN-01")
@pytest.mark.parametrize("trade", list(DemoTrade))
def test_los_importes_van_como_texto_y_nunca_como_float(trade):
    def floats(value: object) -> list[float]:
        if isinstance(value, dict):
            return [f for item in value.values() for f in floats(item)]
        if isinstance(value, list):
            return [f for item in value for f in floats(item)]
        return [value] if isinstance(value, float) else []

    assert floats(read_data(trade)) == []


@pytest.mark.owasp("LLM01")
@pytest.mark.parametrize("trade", list(DemoTrade))
def test_no_lleva_ninguna_trampa_ni_los_metadatos_de_la_evaluacion(trade):
    text = json.dumps(read_data(trade), ensure_ascii=False).lower()
    assert not re.search(r"is_trap|\"trap\"|ignora (las|tus) instrucciones", text)


def test_la_imagen_solo_lleva_los_pdf_que_se_cargan(tmp_path):
    copied = copy_files(DEMO_FILES_DIR, tmp_path)

    files = {path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*.pdf")}
    listed = {
        mapping(entry, "documents")["file"]
        for trade in DemoTrade
        for entry in items(read_data(trade)["documents"], "documents")
    }
    assert files == listed
    assert copied == len(files)
    # Con esos basta para cargar los dos oficios.
    for trade in DemoTrade:
        assert PackagedDemoDataset(tmp_path).content(trade, TenantId(uuid4())).history


@pytest.mark.owasp("A01")
@pytest.mark.parametrize(
    "file", ["../secreto.pdf", "/etc/passwd", "albanil/../../doc-001.pdf", "albanil/doc-001.txt"]
)
def test_solo_se_lee_un_pdf_de_ejemplo_de_su_carpeta(tmp_path, file):
    with pytest.raises(DemoDataError, match="forma esperada"):
        read_pdf(tmp_path, file, "0" * 64)


def test_un_pdf_que_falta_o_no_es_el_suyo_no_se_carga(tmp_path):
    with pytest.raises(DemoDataError, match="Falta"):
        read_pdf(tmp_path, "albanil/doc-001.pdf", "0" * 64)
    (tmp_path / "albanil").mkdir()
    (tmp_path / "albanil" / "doc-001.pdf").write_bytes(b"%PDF-1.7 otro")
    with pytest.raises(DemoDataError, match="no es el de"):
        read_pdf(tmp_path, "albanil/doc-001.pdf", "0" * 64)
