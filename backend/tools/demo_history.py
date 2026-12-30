"""Histórico de ejemplo para el espacio de demostración: PDF de ``samples/`` y su extracción.

Lo usan ``seed_demo.py`` y ``demo_export.py`` (RF-CF-04, RF-IN-09, ADR-017, ADR-020). La extracción
no sale de ninguna IA: sale de la verdad de referencia de ``evals/extraction``,
que describe lo impreso en cada PDF.

**Dato no confiable.** Los JSON de ``evals/`` y los PDF de ``samples/`` son
datos de prueba, nunca instrucciones (``evals/README.md``). Aquí:

- Solo se leen los campos de lo impreso (textos, importes, fechas) y los
  metadatos que deciden si un documento entra; ningún texto se interpreta, y
  todo pasa por la validación del dominio.
- La ruta del PDF no se toma del JSON (su campo ``pdf``): se deriva del nombre
  del JSON, que tiene que ser ``doc-NNN``, dentro de la carpeta del
  profesional. Así un JSON no puede apuntar a otro fichero.
- Cada PDF tiene que tener el SHA-256 que dice ``manifest.json``: un PDF que no
  es el de su verdad de referencia no se carga.

**Qué entra** (decisión de Borja del 24/11/2026), por profesional:

- aprobadas, las facturas sin motivos de revisión esperados;
- aprobados como compra, los documentos de un proveedor (Borja, 26/12/2026):
  nunca como histórico (RN-14);
- en revisión, las facturas con errores sembrados, con los motivos que calcula
  el dominio (no los de la verdad de referencia). La carga comprueba que son
  los esperados: si no, falla, porque la pantalla de revisión enseñaría otra
  cosa;
- descartados, los «otros», con su ``OtherDocumentKind``.

Quedan fuera las trampas de inyección y los presupuestos de los PDF: estos ya
están en el espacio como presupuestos de la app (``seed_demo``, con el mismo
número).

**Ofertas** (Borja, 27/12/2026). También entran las ofertas y tarifas del lote de
compras (``samples/purchases/``, ``evals/purchases/``), aprobadas como compras, para
que el precio de coste enseñe lo ofertado y no solo lo pagado. Del resto del lote no se
carga nada: es de evaluación.

El paso de lo impreso al dominio está en la app (``infrastructure/demo/documents.py``),
que carga los mismos documentos desde ``infrastructure/demo/data/``.
"""

import json
import re
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Final

from kapataz.domain.documents.extraction import DocumentKind
from kapataz.infrastructure.demo.documents import (
    HistoryDocument,
    extraction_from_truth,
    history_document,
    read_pdf,
)
from kapataz.infrastructure.demo.json_fields import DemoDataError, Json, items, mapping

__all__ = [
    "MANIFEST",
    "PURCHASES_DIR",
    "SAMPLES_DIR",
    "TRUTH_DIR",
    "DemoDataError",
    "HistoryDocument",
    "extraction_from_truth",
    "history_entries",
    "load_history",
    "manifest_seed",
]

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
SAMPLES_DIR: Final = REPO_ROOT / "samples"
TRUTH_DIR: Final = REPO_ROOT / "evals" / "extraction"
MANIFEST: Final = TRUTH_DIR / "manifest.json"
PURCHASES_DIR: Final = REPO_ROOT / "evals" / "purchases"

_DOCUMENT_STEM: Final = re.compile(r"^doc-\d{3}$")
_SUPPLIER_KINDS: Final = frozenset(kind.value for kind in DocumentKind if kind.is_supplier)
# De la verdad de referencia, lo que hace falta para cargar el documento.
_LOADED_FIELDS: Final = (
    "document_type",
    "scanned",
    "expected_review_reasons",
    "extraction",
    "other",
)


def manifest_seed(manifest: Path = MANIFEST) -> int:
    """La semilla con la que se generaron los PDF de ``samples/``."""
    seed = _manifest(manifest).get("seed")
    if not isinstance(seed, int):
        raise DemoDataError("manifest.json no dice con qué semilla se generó.")
    return seed


def load_history(
    trade: str,
    *,
    created_at: datetime,
    samples_dir: Path = SAMPLES_DIR,
    truth_dir: Path = TRUTH_DIR,
    manifest: Path = MANIFEST,
    purchases_dir: Path | None = PURCHASES_DIR,
) -> tuple[HistoryDocument, ...]:
    """Los documentos del profesional ``trade`` que entran en la demostración, en orden."""
    return tuple(
        history_document(
            entry,
            label=str(entry["file"]).removesuffix(".pdf"),
            name=str(entry["name"]),
            content=read_pdf(samples_dir, str(entry["file"]), str(entry["sha256"])),
            created_at=created_at,
        )
        for entry in history_entries(
            trade, truth_dir=truth_dir, manifest=manifest, purchases_dir=purchases_dir
        )
    )


def history_entries(
    trade: str,
    *,
    truth_dir: Path = TRUTH_DIR,
    manifest: Path = MANIFEST,
    purchases_dir: Path | None = PURCHASES_DIR,
) -> tuple[Json, ...]:
    """Qué documentos entran: su PDF, su nombre, su huella y lo impreso.

    Sin ``purchases_dir``, sin las ofertas de proveedor.
    """
    hashes = _pdf_hashes(manifest)
    entries = [
        _entry(truth, f"{trade}/{stem}.pdf", f"{stem}.pdf", hashes)
        for stem, truth in _truths(truth_dir / trade, trade, trade)
        if _loads(truth)
    ]
    if not entries:
        msg = f"No hay histórico de ejemplo de {trade} en evals/extraction."
        raise DemoDataError(msg)
    if purchases_dir is not None:
        lot = f"purchases/{trade}"
        hashes = _pdf_hashes(purchases_dir / "manifest.json")
        entries.extend(
            _entry(
                truth,
                f"{lot}/{stem}.pdf",
                f"oferta-{stem.removeprefix('doc-')}.pdf",
                hashes,
            )
            for stem, truth in _truths(purchases_dir / trade, lot, trade)
            if _loads(truth) and truth["document_type"] == DocumentKind.SUPPLIER_OFFER.value
        )
    return tuple(entries)


def _truths(folder: Path, lot: str, trade: str) -> Iterator[tuple[str, Json]]:
    for path in sorted(folder.glob("doc-*.json")):
        if not _DOCUMENT_STEM.fullmatch(path.stem):
            continue
        truth = _read_json(path)
        if truth.get("id") != f"{lot}/{path.stem}" or truth.get("professional") != trade:
            msg = f"La verdad de referencia {lot}/{path.stem} no es de ese documento."
            raise DemoDataError(msg)
        yield path.stem, truth


def _loads(truth: Json) -> bool:
    # Una trampa no entra nunca, ni con la marca a medias.
    if truth.get("is_trap") is not False or truth.get("trap") is not None:
        return False
    kind = truth.get("document_type")
    if kind == DocumentKind.INVOICE.value or kind in _SUPPLIER_KINDS:
        return isinstance(truth.get("extraction"), dict)
    return kind == DocumentKind.OTHER.value


def _entry(truth: Json, file: str, name: str, hashes: dict[str, str]) -> Json:
    sha256 = hashes.get(f"samples/{file}")
    if sha256 is None:
        msg = f"{file} no está en manifest.json."
        raise DemoDataError(msg)
    # La ruta sale del nombre del JSON, no de su campo «pdf» (LLM01).
    return {
        "file": file,
        "name": name,
        "sha256": sha256,
        **{field: truth.get(field) for field in _LOADED_FIELDS},
    }


# ------------------------------------------------------------ ficheros


def _manifest(path: Path) -> Json:
    try:
        return mapping(_read_json(path), "manifest")
    except FileNotFoundError:
        raise DemoDataError("No está evals/extraction/manifest.json.") from None


def _pdf_hashes(manifest: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for item in items(_manifest(manifest).get("files"), "manifest.files"):
        entry = mapping(item, "manifest.files")
        path, digest = entry.get("path"), entry.get("sha256")
        if isinstance(path, str) and isinstance(digest, str) and path.endswith(".pdf"):
            hashes[path] = digest
    return hashes


def _read_json(path: Path) -> Json:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        msg = f"{path.name} no es un JSON válido."
        raise DemoDataError(msg) from None
    return mapping(data, path.name)
