"""Lote de reserva de RNF-17: aparte, con otra semilla, completo y medible (docs/04 §4.2).

Leen ``samples/holdout/`` y ``evals/privacy/holdout/`` tal como están en el
repositorio y comprueban, sobre los JSON y sin el código del generador cuando se
puede, lo que hace falta para que el 98 % de RNF-17 signifique algo: bastantes
nombres no registrados y todos distintos, escaneados para el OCR, la marca de
registrado coherente con la cuenta de evaluación y nada que confunda una palabra
suelta de una persona con otro dato.

Marcador infra en todo el módulo: verifican el dataset de la evaluación de fugas, no
RNF-17, que se mide contra la seudonimización (``tools/measure_ingestion.py`` y
``backend/tests/evals/``). Estas pruebas no ejecutan la seudonimización sobre el lote:
así no se ajusta nada mirándolo.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

import pytest
from jsonschema import Draft202012Validator

from synthetic.build import DEFAULT_SEED
from synthetic.holdout import (
    HOLDOUT_PDFS,
    HOLDOUT_SCANNED,
    HOLDOUT_SEED,
    HOLDOUT_TEXTS,
    build_holdout,
)
from synthetic.names import NAME_PARTICLES, fold
from synthetic.output import HOLDOUT, check_lot, holdout_output, render_all
from synthetic.schema import extraction_schema, privacy_texts_schema
from tests.unit.tools.synthetic_support import (
    EVALS,
    HOLDOUT_EVALS,
    HOLDOUT_SAMPLES,
    PURCHASES_SAMPLES,
    REPO_ROOT,
    SAMPLES,
    assert_unreachable_phones,
    normalize,
    pdf_pages_text,
)

if TYPE_CHECKING:
    from synthetic.holdout import HoldoutDataset
    from synthetic.output import LotOutput

pytestmark = pytest.mark.infra("lote de reserva de la evaluación de fugas (ADR-020), no RNF-17")

# Presupuesto de tamaño de los lotes de ajuste y de reserva (encargo del Bloque 3). El de
# compras tiene el suyo (``test_synthetic_purchases``).
MAX_SAMPLES_BYTES = 10_000_000
# Nombres no registrados que necesita el 98 %: con 300, cada fallo vale 0,33 puntos, el
# umbral admite 6 y, sin fallos, la cota superior al 95 % de la tasa de fallo es del 1 %.
MIN_UNREGISTERED_NAMES = 300
TRADES = ("electricista", "albanil")


@pytest.fixture(scope="module")
def holdout() -> HoldoutDataset:
    return build_holdout()


@pytest.fixture(scope="module")
def output(holdout: HoldoutDataset) -> LotOutput:
    return holdout_output(holdout, render_all(holdout.dataset, lot=HOLDOUT))


@pytest.fixture(scope="module")
def documents() -> dict[str, dict[str, Any]]:
    found = {}
    for path in sorted(HOLDOUT_EVALS.glob("*/doc-*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        found[data["id"]] = data
    return found


@pytest.fixture(scope="module")
def texts() -> dict[str, list[dict[str, Any]]]:
    found = {}
    for trade in TRADES:
        data = json.loads((HOLDOUT_EVALS / "texts" / f"{trade}.json").read_text(encoding="utf-8"))
        assert data["professional"] == trade
        found[trade] = data["cases"]
    return found


@pytest.fixture(scope="module")
def accounts() -> dict[str, dict[str, Any]]:
    data = json.loads((HOLDOUT_EVALS / "accounts.json").read_text(encoding="utf-8"))
    return {account["professional"]: account for account in data["accounts"]}


def _manifest(path: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((REPO_ROOT / path).read_text(encoding="utf-8"))
    return data


def _registered(account: dict[str, Any]) -> set[tuple[str, str]]:
    """Lo registrado en la cuenta de evaluación, leído de ``accounts.json``."""
    owner = account["owner"]
    found = {("nombre", name) for name in owner["names"]}
    found |= {
        ("nif", owner["tax_id"]),
        ("direccion", owner["address"]),
        ("telefono", owner["phone"]),
        ("email", owner["email"]),
        ("iban", owner["iban"]),
    }
    for customer in account["customers"]:
        found |= {
            ("nombre", customer["name"]),
            ("nif", customer["tax_id"]),
            ("direccion", customer["address"]),
        }
    return found


def _components(name: str) -> list[str]:
    words = re.findall(r"[^\W\d_]+", name)
    return [fold(w) for w in words if fold(w) not in NAME_PARTICLES and len(w) > 1]


# ------------------------------------------------------------------ lote aparte


def test_lo_regenerado_coincide_con_lo_versionado(output: LotOutput) -> None:
    assert check_lot(REPO_ROOT, output) == []


def test_es_un_lote_aparte_con_otra_semilla_y_otras_personas(
    accounts: dict[str, dict[str, Any]],
) -> None:
    holdout = _manifest("evals/privacy/holdout/manifest.json")
    main = _manifest("evals/extraction/manifest.json")
    assert holdout["seed"] == HOLDOUT_SEED != main["seed"] == DEFAULT_SEED
    assert (holdout["lot"], main["lot"]) == ("reserva", "ajuste")
    main_names = {
        item["value"]
        for path in EVALS.glob("*/doc-*.json")
        for item in json.loads(path.read_text(encoding="utf-8"))["personal_data"]
    }
    for account in accounts.values():
        assert not set(account["owner"]["names"]) & main_names
        assert not {customer["name"] for customer in account["customers"]} & main_names


def test_el_manifiesto_cubre_cada_fichero_del_lote() -> None:
    manifest = _manifest("evals/privacy/holdout/manifest.json")
    paths = {entry["path"] for entry in manifest["files"]}
    on_disk = {p.relative_to(REPO_ROOT).as_posix() for p in HOLDOUT_SAMPLES.rglob("*")}
    on_disk |= {
        p.relative_to(REPO_ROOT).as_posix()
        for p in HOLDOUT_EVALS.rglob("*")
        if p.name != "manifest.json"
    }
    on_disk = {path for path in on_disk if (REPO_ROOT / path).is_file()}
    # El esquema de la verdad de referencia es el del lote de ajuste, y queda cubierto.
    assert paths == on_disk | {"evals/extraction/extraction.schema.v1.json"}


def test_los_dos_primeros_lotes_caben_en_el_presupuesto() -> None:
    main = _manifest("evals/extraction/manifest.json")["summary"]["samples_bytes"]
    holdout = _manifest("evals/privacy/holdout/manifest.json")["summary"]["samples_bytes"]
    on_disk = sum(
        p.stat().st_size
        for p in SAMPLES.rglob("*")
        if p.is_file() and PURCHASES_SAMPLES not in p.parents
    )
    assert main + holdout == on_disk < MAX_SAMPLES_BYTES


def test_cada_json_valida_contra_su_esquema(documents: dict[str, dict[str, Any]]) -> None:
    for schema, items in (
        (extraction_schema(), list(documents.values())),
        (
            privacy_texts_schema(),
            [
                json.loads(path.read_text(encoding="utf-8"))
                for path in sorted((HOLDOUT_EVALS / "texts").glob("*.json"))
            ],
        ),
    ):
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
        assert items
        for item in items:
            errors = [error.message for error in validator.iter_errors(item)]
            assert not errors, errors[:3]
    stored = json.loads((HOLDOUT_EVALS / "texts.schema.v1.json").read_text(encoding="utf-8"))
    assert stored == privacy_texts_schema()


def test_la_construccion_es_determinista(holdout: HoldoutDataset) -> None:
    again = build_holdout()
    assert again.texts == holdout.texts
    assert again.dataset == holdout.dataset
    other = build_holdout(HOLDOUT_SEED + 1)
    first = holdout.texts[next(iter(holdout.texts))]
    assert other.texts[next(iter(other.texts))] != first


# ------------------------------------------------------------------ tamaño


def test_bastantes_nombres_no_registrados_y_todos_distintos(
    documents: dict[str, dict[str, Any]],
    texts: dict[str, list[dict[str, Any]]],
) -> None:
    names = [
        item["value"]
        for truth in documents.values()
        for item in truth["personal_data"]
        if item["kind"] == "nombre" and not item["registered"]
    ]
    names += [
        item["value"]
        for cases in texts.values()
        for case in cases
        for item in case["personal_data"]
        if item["kind"] == "nombre" and not item["registered"]
    ]
    assert len(names) >= MIN_UNREGISTERED_NAMES
    assert len(names) == len(set(names))
    # Ningún apellido se repite: un fallo de detección no se multiplica por repetición.
    # El último componente es siempre un apellido («Apellido Apellido, Nombre» incluido).
    surnames = [_components(name.split(",")[0])[-1] for name in names]
    assert len(surnames) == len(set(surnames))
    summary = _manifest("evals/privacy/holdout/manifest.json")["summary"]["personal_data"]
    assert summary["unregistered_names"] == len(names)


def test_documentos_y_escaneados_para_medir_el_ocr(documents: dict[str, dict[str, Any]]) -> None:
    for trade in TRADES:
        own = [t for t in documents.values() if t["professional"] == trade]
        assert len(own) == HOLDOUT_PDFS
        scanned = [t for t in own if t["scanned"]]
        assert len(scanned) == HOLDOUT_SCANNED
        # Escaneados de maquetaciones distintas, con identificadores registrados que leer.
        assert len({t["layout"] for t in scanned}) == HOLDOUT_SCANNED
        for truth in scanned:
            kinds = {i["kind"] for i in truth["personal_data"] if i["registered"]}
            assert {"nif", "telefono", "email", "nombre", "direccion"} <= kinds
            assert all(page == "" for page in pdf_pages_text(REPO_ROOT / truth["pdf"]))
        assert all(t["pages"] == 1 for t in own)
        assert all(t["document_type"] in {"factura", "presupuesto"} for t in own)
        assert not any(t["is_trap"] or t["seeded_errors"] for t in own)


def test_textos_por_profesional_con_una_persona_no_registrada_cada_uno(
    texts: dict[str, list[dict[str, Any]]],
) -> None:
    for trade, cases in texts.items():
        assert len(cases) == HOLDOUT_TEXTS
        assert [case["id"] for case in cases] == [
            f"holdout/{trade}/txt-{n:03d}" for n in range(1, HOLDOUT_TEXTS + 1)
        ]
        assert {case["channel"] for case in cases} == {"dictado", "nota"}
        for case in cases:
            unregistered = [
                i for i in case["personal_data"] if i["kind"] == "nombre" and not i["registered"]
            ]
            assert len(unregistered) == 1, case["id"]
            positions = [case["text"].find(i["value"]) for i in case["personal_data"]]
            assert all(position >= 0 for position in positions), case["id"]


# ------------------------------------------------------------------ verdad de referencia


def test_registrado_coincide_con_la_cuenta_de_evaluacion(
    documents: dict[str, dict[str, Any]],
    texts: dict[str, list[dict[str, Any]]],
    accounts: dict[str, dict[str, Any]],
) -> None:
    items = [
        (truth["professional"], item)
        for truth in documents.values()
        for item in truth["personal_data"]
    ]
    items += [
        (trade, item)
        for trade, cases in texts.items()
        for case in cases
        for item in case["personal_data"]
    ]
    for trade, item in items:
        registered = (item["kind"], item["value"]) in _registered(accounts[trade])
        assert item["registered"] == registered, item
        assert registered == (item["holder"] in {"profesional", "cliente"}), item


def test_las_personas_no_registradas_no_comparten_palabras_con_la_cuenta(
    documents: dict[str, dict[str, Any]],
    texts: dict[str, list[dict[str, Any]]],
    accounts: dict[str, dict[str, Any]],
) -> None:
    """Una palabra suelta de una persona en lo que llega a Claude solo puede venir de ella."""
    for trade in TRADES:
        account_words = {
            word for _, value in _registered(accounts[trade]) for word in _components(value)
        }
        own = [t for t in documents.values() if t["professional"] == trade]
        items = [item for truth in own for item in truth["personal_data"]]
        items += [item for case in texts[trade] for item in case["personal_data"]]
        for item in items:
            if item["kind"] == "nombre" and not item["registered"]:
                assert not set(_components(item["value"])) & account_words, item


def test_los_datos_de_los_pdf_vectoriales_estan_impresos(
    documents: dict[str, dict[str, Any]],
) -> None:
    for truth in documents.values():
        if truth["scanned"]:
            continue
        text = " ".join(pdf_pages_text(REPO_ROOT / truth["pdf"]))
        for item in truth["personal_data"]:
            assert normalize(item["value"]) in text, (truth["id"], item)


def test_ningun_telefono_del_lote_se_puede_marcar(
    documents: dict[str, dict[str, Any]],
) -> None:
    for path in HOLDOUT_EVALS.rglob("*.json"):
        assert_unreachable_phones(path.read_text(encoding="utf-8"), path.name)
    for truth in documents.values():
        assert_unreachable_phones(" ".join(pdf_pages_text(REPO_ROOT / truth["pdf"])), truth["id"])
