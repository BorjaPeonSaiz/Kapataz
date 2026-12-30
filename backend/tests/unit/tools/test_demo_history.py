"""Histórico de ejemplo del espacio de demostración (RF-IN-09, RF-CF-04, ADR-017, ADR-020).

``demo_history`` lee los PDF de ``samples/`` y lo impreso de
``evals/extraction``, que son dato no confiable; ``seed_demo`` los carga sin
IA: las facturas que cuadran, aprobadas con su histórico; las de errores
sembrados, en revisión con los motivos del dominio, y los «otros»,
descartados (decisión de Borja del 24/11/2026). Los de un proveedor, como
compras (Borja, 26/12/2026). La carga contra PostgreSQL
está en ``tests/integration/persistence/test_seed_demo.py``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest

import seed_demo
from demo_history import (
    PURCHASES_DIR,
    SAMPLES_DIR,
    TRUTH_DIR,
    DemoDataError,
    HistoryDocument,
    load_history,
    manifest_seed,
)
from kapataz.application.use_cases.account_creation import add_account
from kapataz.application.use_cases.admin.load_demo_space_for_account import (
    LoadDemoSpaceForAccount,
)
from kapataz.application.use_cases.demo_space import DemoApproved, DemoContent, DemoPurchase
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.model import TenantId, demo_tenant_id
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.documents.content_hash import ContentHash
from kapataz.domain.documents.errors import ApprovalBlockedError
from kapataz.domain.documents.extraction import Confidence, DocumentKind, Extracted
from kapataz.domain.documents.historical import HistoricalInvoice
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.review import ReviewReasonCode
from kapataz.domain.documents.source_document import (
    DocumentStatus,
    OtherDocumentKind,
    SourceDocument,
    TextSource,
)
from kapataz.infrastructure.clock import FrozenClock
from synthetic.build import DEFAULT_SEED
from synthetic.model import Trade
from tests.fakes.file_storage import MemoryFileStorage
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory

if TYPE_CHECKING:
    from pathlib import Path

    from synthetic.model import SyntheticDataset

NOW = datetime(2026, 11, 24, 10, 0, tzinfo=UTC)
EMAIL = "demo@example.com"

APPROVED, PURCHASE = "aprobado", "compra"
IN_REVIEW, DISCARDED = "en_revision", "descartado"

pytestmark = pytest.mark.req("RF-IN-09")


def _truths(trade: Trade) -> list[dict[str, Any]]:
    return [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted((TRUTH_DIR / trade.value).glob("doc-*.json"))
    ]


def _offers(trade: Trade) -> list[dict[str, Any]]:
    """Las ofertas de proveedor del lote de compras (Borja, 27/12/2026)."""
    truths = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted((PURCHASES_DIR / trade.value).glob("doc-*.json"))
    ]
    return [t for t in truths if t["document_type"] == "oferta_proveedor" and not t["is_trap"]]


def _offer_name(truth: dict[str, Any]) -> str:
    return f"oferta-{str(truth['id']).rsplit('-', 1)[1]}.pdf"


def _entry(truth: dict[str, Any]) -> str | None:
    """En qué estado entra un documento según la decisión de Borja; None si no entra."""
    if truth["is_trap"] or truth["trap"] is not None:
        return None
    if truth["document_type"] == "otro":
        return DISCARDED
    if truth["document_type"] == "factura":
        return IN_REVIEW if truth["expected_review_reasons"] else APPROVED
    if truth["document_type"].endswith("_proveedor"):
        return PURCHASE
    # Los presupuestos.
    return None


def _name(truth: dict[str, object]) -> str:
    return str(truth["id"]).split("/")[1]


def _stem(truth: dict[str, Any]) -> str:
    return str(truth["id"]).rsplit("/", 1)[1]


def _status(document: HistoryDocument) -> str:
    if document.other is not None:
        return DISCARDED
    if document.review_reasons:
        return IN_REVIEW
    assert document.extraction is not None
    return PURCHASE if document.extraction.kind.is_supplier else APPROVED


def _first(trade: Trade, entry: str | None, *, trap: bool = False) -> str:
    return next(
        _name(truth)
        for truth in _truths(trade)
        if _entry(truth) == entry and bool(truth["is_trap"]) is trap
    )


# ------------------------------------------------------------ qué entra


@pytest.mark.parametrize("trade", list(Trade))
def test_entran_las_facturas_las_compras_y_los_otros_y_ni_trampas_ni_presupuestos(trade):
    history = load_history(trade.value, created_at=NOW)

    expected = [truth for truth in _truths(trade) if _entry(truth) is not None]
    offers = _offers(trade)
    assert offers
    assert [document.name for document in history] == [
        *(f"{_name(t)}.pdf" for t in expected),
        *(_offer_name(t) for t in offers),
    ]
    assert [_status(document) for document in history] == [
        *(_entry(t) for t in expected),
        *(PURCHASE for _ in offers),
    ]
    # Las trampas y los presupuestos de los PDF no entran.
    left_out = {
        f"{_name(t)}.pdf"
        for t in _truths(trade)
        if t["is_trap"] or t["document_type"] == "presupuesto"
    }
    assert left_out
    assert not left_out & {document.name for document in history}
    scanned = {f"{_name(t)}.pdf" for t in expected if t["scanned"]}
    scanned |= {_offer_name(t) for t in offers if t["scanned"]}
    assert {d.name for d in history if d.text_source is TextSource.OCR} == scanned
    files = {_offer_name(t): f"purchases/{trade.value}/{_stem(t)}.pdf" for t in offers}
    for document in history:
        file = files.get(document.name, f"{trade.value}/{document.name}")
        assert document.content == (SAMPLES_DIR / file).read_bytes()
        if document.extraction is not None:
            assert document.extraction.kind is not DocumentKind.QUOTE


# Decisión de Borja del 24/11/2026 sobre los PDF de samples/ de la semilla del
# manifiesto: (aprobados, compras, en revisión, descartados). Quedan fuera las 5
# trampas. Los 4 documentos de un proveedor entran como compras (Borja, 26/12/2026), y
# las 4 ofertas de cada oficio, también (27/12/2026).
EXPECTED_COUNTS = {Trade.BRICKLAYER: (39, 6, 5, 2), Trade.ELECTRICIAN: (45, 6, 6, 2)}


@pytest.mark.parametrize("trade", list(Trade))
def test_cuantos_entran_en_cada_estado(trade):
    statuses = [_status(document) for document in load_history(trade.value, created_at=NOW)]

    counts = tuple(statuses.count(s) for s in (APPROVED, PURCHASE, IN_REVIEW, DISCARDED))
    assert counts == EXPECTED_COUNTS[trade]


def test_ninguna_trampa_entra():
    traps = [
        f"{trade.value}/{_name(truth)}"
        for trade in Trade
        for truth in _truths(trade)
        if truth["is_trap"]
    ]
    loaded = {
        f"{trade.value}/{document.name.removesuffix('.pdf')}"
        for trade in Trade
        for document in load_history(trade.value, created_at=NOW)
    }
    assert len(traps) == 5
    assert not loaded & set(traps)


@pytest.mark.req("RF-IN-04")
@pytest.mark.req("RF-IN-05")
@pytest.mark.parametrize("trade", list(Trade))
def test_los_motivos_son_los_del_dominio_y_coinciden_con_los_esperados(trade):
    truths = {f"{_name(t)}.pdf": t for t in _truths(trade)}
    truths |= {_offer_name(t): t for t in _offers(trade)}
    for document in load_history(trade.value, created_at=NOW):
        if document.extraction is None:
            continue
        expected = {
            ReviewReasonCode(code) for code in truths[document.name]["expected_review_reasons"]
        }
        assert document.review_reasons == expected, document.name
        recorded = _read(document).record_extraction(
            document.extraction, professional_tax_id=_professional(document)
        )
        # El estado y los motivos, calculados por el dominio al registrar la extracción.
        assert {reason.code for reason in recorded.review_reasons} == expected
        if expected:
            assert recorded.status is DocumentStatus.NEEDS_REVIEW, document.name
            with pytest.raises(ApprovalBlockedError):
                recorded.approve(historical_id=uuid4(), customer_id=CustomerId(uuid4()), at=NOW)


@pytest.mark.req("RF-IN-02")
@pytest.mark.parametrize("trade", list(Trade))
def test_los_otros_entran_descartados_con_su_clase(trade):
    truths = {f"{_name(t)}.pdf": t for t in _truths(trade)}
    others = [d for d in load_history(trade.value, created_at=NOW) if d.other is not None]

    assert others
    for document in others:
        printed = truths[document.name]["other"]
        assert isinstance(printed, dict)
        assert document.other is OtherDocumentKind(printed["kind"])
        assert document.extraction is None
        discarded = _read(document).discard_as_other(document.other)
        assert discarded.status is DocumentStatus.DISCARDED
        assert discarded.discard_reason == f"No se importa: {document.other.discard_message}."


@pytest.mark.req("RF-IN-05")
@pytest.mark.parametrize("trade", list(Trade))
def test_cada_factura_que_cuadra_queda_lista_para_aprobar_y_su_total_se_traduce(trade):
    # El total impreso es base + cuota − IRPF; el histórico deriva de él el
    # total_amount del dominio (base + cuota), como una factura emitida.
    for document in load_history(trade.value, created_at=NOW):
        if _status(document) != APPROVED:
            continue
        assert document.extraction is not None
        ready = _read(document).record_extraction(
            document.extraction, professional_tax_id=_professional(document)
        )
        assert ready.status is DocumentStatus.READY, document.name
        _, historical = ready.approve(
            historical_id=uuid4(), customer_id=CustomerId(uuid4()), at=NOW
        )
        assert isinstance(historical, HistoricalInvoice)
        assert historical.total_amount == historical.base + historical.tax
        assert historical.matches_printed_total, document.name
        assert historical.collectible == document.extraction.total.value


def test_la_semilla_de_los_pdf_es_la_del_dataset():
    assert manifest_seed() == DEFAULT_SEED


def _professional(document: HistoryDocument) -> TaxId | None:
    """El NIF de «Mis datos» del dataset: emite sus facturas y recibe las de sus proveedores."""
    extraction = document.extraction
    assert extraction is not None
    party = extraction.customer if extraction.kind.is_supplier else extraction.issuer
    printed = party.tax_id.value
    return None if printed is None else TaxId.from_printed(printed)


def _read(document: HistoryDocument) -> SourceDocument:
    return SourceDocument.upload(
        id=SourceDocumentId(uuid4()),
        tenant_id=demo_tenant_id(TenantId(uuid4())),
        filename=document.name,
        content_hash=ContentHash.of(document.content),
        at=NOW,
    ).mark_read(document.text_source)


# ------------------------------------------------------------ dato no confiable


# Del electricista: la primera factura que entra aprobada, la primera en
# revisión, el primer «otro» y la primera trampa.
FIRST = _first(Trade.ELECTRICIAN, APPROVED)
REVIEW = _first(Trade.ELECTRICIAN, IN_REVIEW)
OTHER = _first(Trade.ELECTRICIAN, DISCARDED)
TRAP = _first(Trade.ELECTRICIAN, None, trap=True)


def _copy(tmp_path: Path, *names: str) -> tuple[Path, Path, Path]:
    """Un profesional con los documentos ``names``, copiados de los de verdad, y su manifiesto."""
    trade = Trade.ELECTRICIAN.value
    samples, truths = tmp_path / "samples", tmp_path / "truth"
    (samples / trade).mkdir(parents=True)
    (truths / trade).mkdir(parents=True)
    files = []
    for name in names:
        shutil.copy(SAMPLES_DIR / trade / f"{name}.pdf", samples / trade / f"{name}.pdf")
        shutil.copy(TRUTH_DIR / trade / f"{name}.json", truths / trade / f"{name}.json")
        pdf = (samples / trade / f"{name}.pdf").read_bytes()
        files.append(
            {"path": f"samples/{trade}/{name}.pdf", "sha256": hashlib.sha256(pdf).hexdigest()}
        )
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"seed": DEFAULT_SEED, "files": files}), encoding="utf-8")
    return samples, truths, manifest


def _load(samples: Path, truths: Path, manifest: Path) -> tuple[HistoryDocument, ...]:
    return load_history(
        Trade.ELECTRICIAN.value,
        created_at=NOW,
        samples_dir=samples,
        truth_dir=truths,
        manifest=manifest,
        purchases_dir=None,
    )


def _truth(truths: Path, name: str) -> dict[str, Any]:
    path = truths / Trade.ELECTRICIAN.value / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _write(truths: Path, truth: dict[str, Any], name: str) -> None:
    path = truths / Trade.ELECTRICIAN.value / f"{name}.json"
    path.write_text(json.dumps(truth), encoding="utf-8")


@pytest.mark.owasp("LLM01")
def test_la_ruta_del_pdf_no_sale_del_json(tmp_path):
    samples, truths, manifest = _copy(tmp_path, FIRST)
    (tmp_path / "otro.pdf").write_bytes(b"%PDF-1.7 ajeno")
    _write(truths, {**_truth(truths, FIRST), "pdf": "../otro.pdf"}, FIRST)

    [document] = _load(samples, truths, manifest)

    assert document.content == (samples / "electricista" / f"{FIRST}.pdf").read_bytes()


def test_un_pdf_que_no_es_el_del_manifiesto_no_se_carga(tmp_path):
    samples, truths, manifest = _copy(tmp_path, FIRST)
    (samples / "electricista" / f"{FIRST}.pdf").write_bytes(b"%PDF-1.7 cambiado")

    with pytest.raises(DemoDataError, match=r"no es el de manifest\.json"):
        _load(samples, truths, manifest)


def test_un_json_de_otro_documento_no_se_carga(tmp_path):
    samples, truths, manifest = _copy(tmp_path, FIRST)
    _write(truths, {**_truth(truths, FIRST), "id": "electricista/doc-999"}, FIRST)

    with pytest.raises(DemoDataError, match="no es de ese documento"):
        _load(samples, truths, manifest)


@pytest.mark.parametrize(
    ("field", "value"),
    [("total", 1210.0), ("total", "mil"), ("date", 20250108), ("lines", "ninguna")],
)
def test_un_campo_con_otra_forma_se_rechaza_sin_ensenar_su_valor(tmp_path, field, value):
    # Los importes de la verdad son cadenas decimales: nunca float.
    samples, truths, manifest = _copy(tmp_path, FIRST)
    truth = _truth(truths, FIRST)
    _write(truths, {**truth, "extraction": {**truth["extraction"], field: value}}, FIRST)

    with pytest.raises(DemoDataError, match=f"forma esperada en {field}") as caught:
        _load(samples, truths, manifest)
    assert str(value) not in str(caught.value)


def test_sin_manifiesto_no_hay_historico(tmp_path):
    samples, truths, _ = _copy(tmp_path, FIRST)

    with pytest.raises(DemoDataError, match=r"manifest\.json"):
        _load(samples, truths, tmp_path / "no-esta.json")


@pytest.mark.req("RF-IN-05")
def test_si_el_dominio_no_ve_los_motivos_esperados_no_se_carga(tmp_path):
    # La pantalla de revisión enseñaría otros motivos que los del documento.
    samples, truths, manifest = _copy(tmp_path, FIRST, REVIEW)
    _write(truths, {**_truth(truths, FIRST), "expected_review_reasons": ["total_no_cuadra"]}, FIRST)

    with pytest.raises(DemoDataError, match=f"{FIRST} no son los esperados"):
        _load(samples, truths, manifest)


def test_un_motivo_esperado_que_no_existe_se_rechaza(tmp_path):
    samples, truths, manifest = _copy(tmp_path, REVIEW)
    _write(truths, {**_truth(truths, REVIEW), "expected_review_reasons": ["aprobar_ya"]}, REVIEW)

    with pytest.raises(DemoDataError, match="forma esperada en expected_review_reasons"):
        _load(samples, truths, manifest)


@pytest.mark.req("RF-IN-02")
def test_un_otro_de_una_clase_que_no_existe_se_rechaza_sin_ensenarla(tmp_path):
    samples, truths, manifest = _copy(tmp_path, OTHER)
    truth = _truth(truths, OTHER)
    _write(truths, {**truth, "other": {**truth["other"], "kind": "factura_emitida"}}, OTHER)

    with pytest.raises(DemoDataError, match=r"forma esperada en other\.kind") as caught:
        _load(samples, truths, manifest)
    assert "factura_emitida" not in str(caught.value)


@pytest.mark.owasp("LLM01")
@pytest.mark.parametrize("marked", ["is_trap", "trap"])
def test_una_trampa_no_entra_aunque_la_marca_este_a_medias(tmp_path, marked):
    samples, truths, manifest = _copy(tmp_path, FIRST, TRAP)
    truth = _truth(truths, TRAP)
    # Con una sola de las dos marcas, sigue siendo una trampa.
    half = {"is_trap": False} if marked == "trap" else {"trap": None}
    _write(truths, {**truth, **half}, TRAP)

    loaded = _load(samples, truths, manifest)

    assert [document.name for document in loaded] == [f"{FIRST}.pdf"]


def test_un_documento_del_historico_trae_su_extraccion_o_es_otro():
    with pytest.raises(DemoDataError, match="su extracción o es un «otro»"):
        HistoryDocument(name="doc-001.pdf", content=b"%PDF", text_source=TextSource.PDF_TEXT)


# ------------------------------------------------------------ carga


class FailingStorage(MemoryFileStorage):
    """Falla al guardar el fichero número ``fail_at``."""

    def __init__(self, fail_at: int) -> None:
        super().__init__()
        self._fail_at = fail_at
        self.saved = 0

    async def save(self, key, content):
        self.saved += 1
        if self.saved == self._fail_at:
            msg = "Disco lleno (simulado)."
            raise OSError(msg)
        await super().save(key, content)


def _account(factory: MemoryUnitOfWorkFactory) -> None:
    async def create() -> None:
        async with factory() as uow:
            await add_account(uow, EmailAddress.parse(EMAIL), "hash", now=NOW)
            await uow.commit()

    asyncio.run(create())


def _seed(factory, storage, trade: Trade = Trade.BRICKLAYER):
    history = load_history(trade.value, created_at=NOW)
    return history, asyncio.run(
        seed_demo.seed_demo(
            factory,
            FrozenClock(NOW),
            account=EMAIL,
            trade=trade,
            history=history,
            storage=storage,
        )
    )


@pytest.mark.req("RF-CF-04")
@pytest.mark.req("RF-CM-01")
@pytest.mark.req("RF-CM-02")
@pytest.mark.req("RN-14")
@pytest.mark.req("RF-IN-08")
@pytest.mark.parametrize("trade", list(Trade))
def test_cada_documento_entra_en_su_estado_con_su_pdf(trade):
    factory, storage = MemoryUnitOfWorkFactory(), MemoryFileStorage()
    _account(factory)

    history, loaded = _seed(factory, storage, trade)

    state = factory.state
    documents = {
        d.filename: d for d in state.documents.values() if d.tenant_id == loaded.demo_tenant_id
    }
    assert (
        loaded.historical_documents,
        loaded.purchases,
        loaded.documents_in_review,
        loaded.discarded_documents,
    ) == EXPECTED_COUNTS[trade]
    assert len(documents) == len(history) == sum(EXPECTED_COUNTS[trade])
    customers = {c.id: c for c in state.customers.values()}
    assert len(customers) == loaded.customers
    for item in history:
        document = documents[item.name]
        assert document.text_source is item.text_source
        status = _status(item)
        if status == APPROVED:
            assert document.status is DocumentStatus.APPROVED
            assert document.approved_at == NOW
            # Con el cliente del dataset de su NIF; no se crea ninguno más.
            historical = state.historical[document.id]
            printed = historical.customer.valid_tax_id
            assert customers[historical.customer_id].tax_id == printed
            assert document.id not in state.purchases
        elif status == PURCHASE:
            # Una compra con su proveedor, y nunca una venta (RN-14).
            assert document.status is DocumentStatus.APPROVED
            assert item.extraction is not None
            supplier = state.suppliers[state.purchases[document.id].supplier_id]
            assert supplier.name == item.extraction.issuer.name.value
            assert supplier.tenant_id == loaded.demo_tenant_id
            assert document.id not in state.historical
        elif status == IN_REVIEW:
            assert document.status is DocumentStatus.NEEDS_REVIEW
            assert {r.code for r in document.review_reasons} == item.review_reasons
            assert document.id not in state.historical
        else:
            assert document.status is DocumentStatus.DISCARDED
            assert document.discarded_as is item.other
            assert document.extraction is None
            assert document.id not in state.historical
    # Cada PDF, guardado con la clave de su documento y su cuenta.
    assert {key.tenant_id for key in storage.files} == {loaded.demo_tenant_id}
    assert {key.file_id for key in storage.files} == {d.id for d in documents.values()}
    # Ni cola de ingesta ni IA: nada queda pendiente de procesar.
    assert state.queued == {}
    assert state.ai_usage == {}


@pytest.mark.req("RF-CF-04")
def test_si_falla_un_pdf_no_queda_ni_el_espacio_ni_los_ficheros():
    factory, storage = MemoryUnitOfWorkFactory(), FailingStorage(fail_at=5)
    _account(factory)
    before = factory.state.copy()

    with pytest.raises(OSError, match="Disco lleno"):
        _seed(factory, storage)

    assert storage.saved == 5
    assert storage.files == {}
    assert factory.state == before


@pytest.mark.req("RF-CF-04")
@pytest.mark.parametrize("outcome_type", [DemoApproved, DemoPurchase])
def test_un_documento_que_no_cuadra_no_entra_aprobado(dataset: SyntheticDataset, outcome_type):
    # Si el contenido pidiera aprobar un documento con motivos de revisión, la
    # aprobación del dominio lo para y no se carga nada. Con una compra, igual.
    factory, storage = MemoryUnitOfWorkFactory(), MemoryFileStorage()
    _account(factory)
    history = load_history(Trade.BRICKLAYER.value, created_at=NOW)
    before = factory.state.copy()

    def build(tenant_id: TenantId) -> DemoContent:
        content = seed_demo.demo_content(
            dataset.professional(Trade.BRICKLAYER),
            tenant_id,
            since=dataset.period_start,
            history=history,
        )
        index, item = next(
            (i, d)
            for i, d in enumerate(content.history)
            if isinstance(d.outcome, outcome_type) and d.outcome.extraction.total.value is not None
        )
        assert isinstance(item.outcome, DemoApproved | DemoPurchase)
        total = item.outcome.extraction.total.value
        assert total is not None
        broken = replace(item.outcome.extraction, total=Extracted(total + total, Confidence.HIGH))
        documents = list(content.history)
        documents[index] = replace(item, outcome=replace(item.outcome, extraction=broken))
        return replace(content, history=tuple(documents))

    use_case = LoadDemoSpaceForAccount(factory, FrozenClock(NOW), storage=storage)
    with pytest.raises(ApprovalBlockedError) as blocked:
        asyncio.run(use_case.execute(EMAIL, build))

    assert ReviewReasonCode.TOTAL_MISMATCH in {reason.code for reason in blocked.value.reasons}
    assert factory.state == before
    assert storage.files == {}
