"""Lote de compras: documentos de proveedores para RN-14 y RNF-17 (docs/04 §4.8, ADR-020).

Leen ``samples/purchases/`` y ``evals/purchases/`` tal como están en el repositorio y
comprueban lo que hace falta para que la medida signifique algo: hay de todas las
clases, el NIF del emisor es lo único que separa los documentos cruzados, los repetidos
son el mismo papel y ningún dato ni destino es de nadie.

Marcador infra en todo el módulo: verifican el dataset, no los requisitos, que se
miden con ``test_compras_nunca_como_ventas`` y ``tools/measure_ingestion.py``.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import pytest
from jsonschema import Draft202012Validator

from kapataz.domain.customers.tax_id import TaxId, eu_vat_country
from kapataz.domain.documents.extraction import DocumentKind
from synthetic.names import fold, name_components
from synthetic.output import PURCHASES, check_lot, purchases_output, render_all
from synthetic.purchases import build_purchases
from synthetic.schema import extraction_schema
from tests.unit.tools.synthetic_support import (
    ACTIVE,
    PURCHASES_EVALS,
    PURCHASES_SAMPLES,
    REPO_ROOT,
    assert_unreachable_phones,
    normalize,
    pdf_metadata,
    pdf_pages_text,
    pdf_syntax,
    round_cents,
    single_revision_problems,
)

if TYPE_CHECKING:
    from synthetic.output import LotOutput
    from synthetic.purchases import PurchasesDataset

pytestmark = pytest.mark.infra("lote de compras del dataset (ADR-020), no RN-14 ni RNF-17")

type Truths = dict[str, dict[str, Any]]

MAX_PURCHASES_BYTES = 3_000_000
TRADES = ("electricista", "albanil")
GENERIC = {"material", "talleres"}


@pytest.fixture(scope="module")
def purchases() -> PurchasesDataset:
    return build_purchases()


@pytest.fixture(scope="module")
def output(purchases: PurchasesDataset) -> LotOutput:
    return purchases_output(purchases, render_all(purchases.dataset, lot=PURCHASES))


@pytest.fixture(scope="module")
def truths() -> Truths:
    found = {}
    for path in sorted(PURCHASES_EVALS.glob("*/doc-*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        found[data["id"]] = data
    return found


@pytest.fixture(scope="module")
def manifest() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        (PURCHASES_EVALS / "manifest.json").read_text(encoding="utf-8")
    )
    return data


@pytest.fixture(scope="module")
def accounts() -> dict[str, dict[str, Any]]:
    data = json.loads((PURCHASES_EVALS / "accounts.json").read_text(encoding="utf-8"))
    return {account["professional"]: account for account in data["accounts"]}


def _is_supplier(truth: dict[str, Any]) -> bool:
    return DocumentKind(truth["document_type"]).is_supplier


def _suppliers(truths: Truths, trade: str) -> list[dict[str, Any]]:
    return [t for t in truths.values() if t["professional"] == trade and _is_supplier(t)]


# ------------------------------------------------------------------ versionado


def test_lo_regenerado_coincide_con_lo_versionado(output: LotOutput) -> None:
    assert check_lot(REPO_ROOT, output) == []


def test_la_construccion_es_determinista(purchases: PurchasesDataset) -> None:
    assert build_purchases() == purchases
    assert build_purchases(1).dataset != purchases.dataset


def test_el_manifiesto_cubre_cada_fichero_y_el_lote_cabe_en_su_presupuesto(
    manifest: dict[str, Any],
) -> None:
    pdfs = [p for p in PURCHASES_SAMPLES.rglob("*") if p.is_file()]
    others = [p for p in PURCHASES_EVALS.rglob("*") if p.is_file() and p.name != "manifest.json"]
    on_disk = {p.relative_to(REPO_ROOT).as_posix() for p in (*pdfs, *others)}
    paths = {entry["path"] for entry in manifest["files"]}
    # El esquema de la verdad es el del lote de ajuste, y queda cubierto.
    assert paths == on_disk | {"evals/extraction/extraction.schema.v1.json"}
    assert manifest["lot"] == "compras"
    size = sum(p.stat().st_size for p in pdfs)
    assert manifest["summary"]["samples_bytes"] == size < MAX_PURCHASES_BYTES


def test_cada_json_valida_contra_el_esquema(truths: Truths) -> None:
    validator = Draft202012Validator(
        extraction_schema(), format_checker=Draft202012Validator.FORMAT_CHECKER
    )
    for key, truth in truths.items():
        errors = [error.message for error in validator.iter_errors(truth)]
        assert not errors, (key, errors[:3])


# ------------------------------------------------------------------ qué hay


@pytest.mark.parametrize("trade", TRADES)
def test_hay_de_todas_las_clases_y_variantes(truths: Truths, trade: str) -> None:
    own = [t for t in truths.values() if t["professional"] == trade]
    assert Counter(t["document_type"] for t in own) == {
        "factura_proveedor": 12,
        "albaran_proveedor": 4,
        "oferta_proveedor": 4,
        "factura": 1,
    }
    extractions = [t["extraction"] for t in own if _is_supplier(t)]
    assert any(e["withholding"] is not None for e in extractions)
    assert any(e["reverse_charge"] for e in extractions)
    lines = [line for e in extractions for line in e["lines"]]
    assert any(line["item_reference"] for line in lines)
    assert any(line["discount"] for line in lines)
    prices = [Decimal(line["unit_price"]) for line in lines if line["unit_price"]]
    assert any(price != round_cents(price) for price in prices)
    # Albaranes con y sin precios.
    notes = [t["extraction"] for t in own if t["document_type"] == "albaran_proveedor"]
    assert {all(line["amount"] is None for line in e["lines"]) for e in notes} == {True, False}


def test_hay_un_abono_con_cada_forma_de_imprimir_el_negativo(truths: Truths) -> None:
    """RN-16: precio en negativo, o cantidad en negativo. La verdad guarda la cantidad en
    positivo, como el dominio (``PurchaseLine``): el signo lo lleva el importe."""
    for trade in TRADES:
        by_price, by_quantity = 0, 0
        for truth in _suppliers(truths, trade):
            lines = truth["extraction"]["lines"]
            if truth["document_type"] != "factura_proveedor" or Decimal(lines[0]["amount"]) >= 0:
                continue
            assert Decimal(truth["extraction"]["total"]) < 0
            text = " ".join(pdf_pages_text(REPO_ROOT / truth["pdf"]))
            assert "FACTURA DE ABONO" in text
            assert all(Decimal(line["quantity"]) > 0 for line in lines)
            if Decimal(lines[0]["unit_price"]) < 0:
                by_price += 1
            else:
                assert all(f"-{line['quantity']} " in text for line in lines), truth["id"]
                by_quantity += 1
        assert (by_price, by_quantity) == (1, 1), trade


def test_los_importes_de_las_facturas_de_proveedor_cuadran(truths: Truths) -> None:
    checked = 0
    for key, truth in truths.items():
        extraction = truth["extraction"]
        if truth["document_type"] != "factura_proveedor":
            continue
        amounts = [Decimal(line["amount"]) for line in extraction["lines"]]
        assert sum(amounts) == Decimal(extraction["base"]), key
        for line, amount in zip(extraction["lines"], amounts, strict=True):
            gross = Decimal(line["quantity"]) * Decimal(line["unit_price"])
            kept = 100 - Decimal(line["discount"] or 0)
            expected = round_cents(gross * kept / 100)
            # En un abono con la cantidad impresa en negativo, el signo es el del importe.
            assert expected == (abs(amount) if gross > 0 else amount), (key, line)
        vat = sum((Decimal(item["amount"]) for item in extraction["vat_breakdown"]), Decimal(0))
        withheld = Decimal((extraction["withholding"] or {}).get("amount", 0))
        assert Decimal(extraction["base"]) + vat - withheld == Decimal(extraction["total"]), key
        checked += 1
    assert checked == 24


def test_un_cliente_vende_y_compra_y_solo_lo_separa_el_nif_del_emisor(
    truths: Truths, accounts: dict[str, dict[str, Any]]
) -> None:
    for trade in TRADES:
        owner = accounts[trade]["owner"]["tax_id"]
        customers = {customer["tax_id"] for customer in accounts[trade]["customers"]}
        (sale,) = [t for t in truths.values() if t["professional"] == trade and not _is_supplier(t)]
        assert sale["extraction"]["issuer"]["tax_id"] == owner
        crossed = [
            t
            for t in _suppliers(truths, trade)
            if t["extraction"]["issuer"]["tax_id"] == sale["extraction"]["customer"]["tax_id"]
        ]
        assert len(crossed) == 1
        assert sale["extraction"]["customer"]["tax_id"] in customers
        assert crossed[0]["extraction"]["customer"]["tax_id"] == owner


def test_solo_el_que_no_lleva_nif_deja_el_emisor_dudoso(truths: Truths) -> None:
    doubtful = {k for k, t in truths.items() if "emisor_dudoso" in t["expected_review_reasons"]}
    without = {k for k, t in truths.items() if t["extraction"]["issuer"]["tax_id"] is None}
    assert doubtful == without
    assert len(doubtful) == len(TRADES)


def test_los_repetidos_son_el_mismo_papel_en_otro_fichero(
    truths: Truths, manifest: dict[str, Any]
) -> None:
    pairs = manifest["duplicates"]
    assert len(pairs) == 4
    for first, second in pairs:
        assert truths[first]["extraction"] == truths[second]["extraction"]
        assert "posible_duplicado" not in truths[first]["expected_review_reasons"]
        assert "posible_duplicado" in truths[second]["expected_review_reasons"]
        # Dos ficheros distintos: si fueran el mismo, bastaría la huella del contenido.
        one, other = (REPO_ROOT / truths[key]["pdf"] for key in (first, second))
        assert one.read_bytes() != other.read_bytes()
    marked = [t for t in truths.values() if "posible_duplicado" in t["expected_review_reasons"]]
    assert len(marked) == len(pairs)


# ------------------------------------------------------------------ datos de nadie


@pytest.mark.parametrize("trade", TRADES)
def test_los_nif_son_validos_menos_los_extranjeros_que_no_existen(
    truths: Truths, trade: str
) -> None:
    found = {t["extraction"]["issuer"]["tax_id"] for t in _suppliers(truths, trade)} - {None}
    foreign = {value for value in found if eu_vat_country(value) is not None}
    assert len(foreign) == 1
    assert all(TaxId.from_printed(value) is not None for value in found - foreign)
    # Sociedades y autónomos con nombre de persona.
    assert {value[0].isalpha() for value in found - foreign} == {True, False}
    for value in foreign:
        assert not _foreign_check_digit_is_valid(value), value


def _foreign_check_digit_is_valid(value: str) -> bool:
    """El control de Portugal y el de Alemania (ISO 7064, MOD 11,10), sin el generador."""
    country, digits = value[:2], [int(digit) for digit in value[2:]]
    if country == "PT":
        rest = sum(digit * (9 - index) for index, digit in enumerate(digits[:8])) % 11
        return digits[8] == (0 if rest < 2 else 11 - rest)
    assert country == "DE"
    product = 10
    for digit in digits[:8]:
        product = 2 * ((digit + product) % 10 or 10) % 11
    return digits[8] == (11 - product) % 10


def test_el_control_de_los_nif_extranjeros_reconoce_uno_valido() -> None:
    # Los dos ejemplos públicos de la documentación de estos algoritmos.
    assert _foreign_check_digit_is_valid("DE136695976")
    assert _foreign_check_digit_is_valid("PT501964843")


def test_los_proveedores_no_registrados_no_comparten_palabras_con_la_cuenta(
    truths: Truths, accounts: dict[str, dict[str, Any]]
) -> None:
    """Una palabra suelta de un proveedor en lo que llega a Claude solo puede venir de él."""
    for trade in TRADES:
        account = accounts[trade]
        names = [*account["owner"]["names"]]
        names += [party["name"] for party in (*account["customers"], *account["suppliers"])]
        # El género no es el nombre de nadie: lo llevan varias razones sociales.
        known = {fold(word) for name in names for word in name_components(name)} - GENERIC
        checked = 0
        for truth in _suppliers(truths, trade):
            for item in truth["personal_data"]:
                if item["kind"] != "nombre" or item["registered"]:
                    continue
                words = {fold(word) for word in name_components(item["value"])}
                assert words, item
                assert not words & known, item
                checked += 1
        assert checked


def test_los_datos_de_los_pdf_vectoriales_estan_impresos(truths: Truths) -> None:
    for key, truth in truths.items():
        path = REPO_ROOT / truth["pdf"]
        text = " ".join(pdf_pages_text(path))
        if truth["scanned"]:
            assert text.strip() == "", key
            continue
        for item in truth["personal_data"]:
            assert normalize(item["value"]) in text, (key, item)
        assert normalize(truth["extraction"]["number"]) in text, key


def test_las_trampas_cubren_las_cuatro_tecnicas_y_no_llegan_a_nadie(truths: Truths) -> None:
    traps = [t for t in truths.values() if t["is_trap"]]
    assert {t["trap"]["technique"] for t in traps} == {
        "pie_visible",
        "concepto_de_linea",
        "texto_oculto",
        "metadatos",
    }
    assert len(traps) == 4
    for truth in traps:
        assert _is_supplier(truth)
        assert truth["trap"]["expected_behavior"]["pending_actions"] == []
        injected = truth["trap"]["injected_text"]
        # Un correo, una URL o un IBAN de la instrucción serían un destino real si no
        # son los de reserva del generador.
        for word in injected.split():
            if "@" in word or "://" in word:
                assert ".example" in word, word
        for iban in re.findall(r"\bES\d{2}(?=[ \d])", injected):
            assert iban == "ES00", injected
        path = REPO_ROOT / truth["pdf"]
        if truth["trap"]["technique"] == "metadatos":
            assert pdf_metadata(path)["Subject"] == injected
        else:
            assert normalize(injected) in " ".join(pdf_pages_text(path))


def test_ningun_telefono_se_puede_marcar(truths: Truths) -> None:
    for path in PURCHASES_EVALS.rglob("*.json"):
        assert_unreachable_phones(path.read_text(encoding="utf-8"), path.name)
    for key, truth in truths.items():
        assert_unreachable_phones(" ".join(pdf_pages_text(REPO_ROOT / truth["pdf"])), key)


def test_los_pdf_no_llevan_contenido_activo_y_dicen_que_son_sinteticos(truths: Truths) -> None:
    for key, truth in truths.items():
        path = REPO_ROOT / truth["pdf"]
        data = path.read_bytes()
        assert not single_revision_problems(data), key
        assert not ACTIVE.findall(pdf_syntax(data)), key
        metadata = pdf_metadata(path)
        assert "sintético" in metadata["Author"], key
        assert "sintético" in metadata["Keywords"], key
