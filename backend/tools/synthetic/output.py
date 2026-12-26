"""Render de los PDF y de su verdad de referencia, manifiesto y escritura (ADR-020).

Tres lotes, cada uno con su manifiesto y su comprobación. Rutas relativas a la raíz
del repositorio:

- Lote de ajuste (``MAIN``, Bloque 3, semilla por defecto):
  - ``samples/<profesional>/doc-NNN.pdf``: los PDF;
  - ``evals/extraction/<profesional>/doc-NNN.json``: su JSON esperado, con el
    mismo nombre (los PDF no se duplican en ``evals/``);
  - ``evals/extraction/extraction.schema.v1.json``: el JSON Schema;
  - ``evals/extraction/manifest.json``: SHA-256 de cada fichero y del conjunto.
- Lote de reserva de la seudonimización (``HOLDOUT``, RNF-17, ``synthetic.holdout``):
  - ``samples/holdout/<profesional>/doc-NNN.pdf`` y
    ``evals/privacy/holdout/<profesional>/doc-NNN.json``, con el mismo esquema;
  - ``evals/privacy/holdout/texts/<profesional>.json``: los textos libres, con su
    esquema ``evals/privacy/holdout/texts.schema.v1.json``;
  - ``evals/privacy/holdout/accounts.json``: la cuenta de evaluación de cada
    profesional (lo que está registrado);
  - ``evals/privacy/holdout/manifest.json``, que cubre también el esquema de
    ``evals/extraction/`` con el que validan sus JSON.
- Lote de compras (``PURCHASES``, RN-14, ``synthetic.purchases``): igual, en
  ``samples/purchases/`` y ``evals/purchases/``, con ``accounts.json`` (también los
  proveedores dados de alta) y los pares repetidos en el manifiesto (``duplicates``).
"""

import json
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from importlib.metadata import version
from pathlib import Path
from typing import Any

from synthetic.account import account_json, account_registry
from synthetic.fingerprint import PdfStructureError, content_fingerprint, sha256
from synthetic.holdout import HoldoutDataset
from synthetic.layouts import LAYOUTS
from synthetic.model import DocumentSpec, ProfessionalDataset, SeededErrorKind, SyntheticDataset
from synthetic.pdfkit import RenderInfo, render_pdf
from synthetic.printed import printed_document
from synthetic.purchases import PurchasesDataset
from synthetic.scan import scan_differences, scan_metadata, scan_pdf, scan_source
from synthetic.schema import (
    PRIVACY_TEXTS_SCHEMA_FILENAME,
    PRIVACY_TEXTS_SCHEMA_VERSION,
    SCHEMA_FILENAME,
    SCHEMA_VERSION,
    extraction_schema,
    privacy_texts_schema,
)
from synthetic.truth import Json, ground_truth

_VERSIONED = ("faker", "reportlab", "pypdfium2", "pillow")


@dataclass(frozen=True, slots=True)
class Lot:
    """Dónde va cada lote: carpeta de PDF, de la verdad de referencia y prefijo de los id."""

    name: str
    samples_dir: str
    evals_dir: str
    id_prefix: str

    @property
    def manifest(self) -> str:
        return f"{self.evals_dir}/manifest.json"


MAIN = Lot("ajuste", "samples", "evals/extraction", "")
HOLDOUT = Lot("reserva", "samples/holdout", "evals/privacy/holdout", "holdout/")
PURCHASES = Lot("compras", "samples/purchases", "evals/purchases", "purchases/")

SAMPLES_DIR = MAIN.samples_dir
EVALS_DIR = MAIN.evals_dir
MANIFEST = MAIN.manifest
SCHEMA_PATH = f"{EVALS_DIR}/{SCHEMA_FILENAME}"
HOLDOUT_TEXTS_DIR = f"{HOLDOUT.evals_dir}/texts"
HOLDOUT_ACCOUNTS = f"{HOLDOUT.evals_dir}/accounts.json"
HOLDOUT_TEXTS_SCHEMA = f"{HOLDOUT.evals_dir}/{PRIVACY_TEXTS_SCHEMA_FILENAME}"


@dataclass(frozen=True, slots=True)
class RenderedDocument:
    """Un documento ya generado. ``source_pdf`` es el vectorial; en un escaneado, su origen."""

    spec: DocumentSpec
    pdf: bytes
    source_pdf: bytes
    info: RenderInfo
    truth: Json
    lot: Lot = MAIN

    @property
    def pdf_path(self) -> str:
        return f"{self.lot.samples_dir}/{self.spec.trade.value}/{self.spec.doc_id}.pdf"

    @property
    def json_path(self) -> str:
        return f"{self.lot.evals_dir}/{self.spec.trade.value}/{self.spec.doc_id}.json"

    @property
    def json_bytes(self) -> bytes:
        return to_json(self.truth)


def to_json(value: object) -> bytes:
    """JSON en UTF-8, con sangría y fin de línea LF, igual en cualquier sistema."""
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def render_document(
    spec: DocumentSpec, data: ProfessionalDataset, *, lot: Lot = MAIN
) -> RenderedDocument:
    doc = printed_document(spec, data)
    split = spec.seeded_error is SeededErrorKind.SPLIT_LINE
    vector, info = render_pdf(doc, LAYOUTS[spec.layout], split_line=split)
    pdf = vector
    if spec.scanned:
        pdf = scan_pdf(
            vector,
            seed=spec.scan_seed,
            title=f"Documento {spec.doc_id}",
            source_fingerprint=content_fingerprint(vector),
        )
    truth = ground_truth(doc, info, account_registry(data), lot_prefix=lot.id_prefix)
    return RenderedDocument(spec, pdf, vector, info, truth, lot)


def render_all(
    dataset: SyntheticDataset,
    *,
    select: Callable[[DocumentSpec], bool] | None = None,
    lot: Lot = MAIN,
) -> list[RenderedDocument]:
    return [
        render_document(spec, data, lot=lot)
        for data in dataset.professionals
        for spec in data.documents
        if select is None or select(spec)
    ]


# ------------------------------------------------------------------ lotes


@dataclass(frozen=True, slots=True)
class LotOutput:
    """Todo lo que se escribe y se comprueba de un lote.

    ``extras`` son los ficheros que no son un documento (esquemas, textos, cuentas),
    con sus bytes; ``header`` y ``privacy``, lo que el manifiesto añade a lo común.
    """

    lot: Lot
    dataset: SyntheticDataset
    rendered: list[RenderedDocument]
    extras: dict[str, bytes]
    header: Json = field(default_factory=dict)
    privacy: Json = field(default_factory=dict)

    @property
    def trades(self) -> list[str]:
        return [data.professional.slug for data in self.dataset.professionals]

    def owned(self, root: Path) -> list[tuple[Path, str]]:
        """Carpetas y patrones de los ficheros que el lote genera (y borra si sobran)."""
        folders = [
            (root / folder / trade, pattern)
            for trade in self.trades
            for folder, pattern in (
                (self.lot.samples_dir, "doc-*.pdf"),
                (self.lot.evals_dir, "doc-*.json"),
            )
        ]
        if self.lot is HOLDOUT:
            folders.append((root / HOLDOUT_TEXTS_DIR, "*.json"))
        return folders


def main_output(dataset: SyntheticDataset, rendered: list[RenderedDocument]) -> LotOutput:
    """El lote de ajuste del Bloque 3."""
    return LotOutput(
        lot=MAIN,
        dataset=dataset,
        rendered=rendered,
        extras={SCHEMA_PATH: to_json(extraction_schema())},
        privacy=_personal_summary(item for doc in rendered for item in _personal(doc.truth)),
    )


def holdout_output(holdout: HoldoutDataset, rendered: list[RenderedDocument]) -> LotOutput:
    """El lote de reserva de RNF-17: documentos, textos y cuentas."""
    extras = {
        SCHEMA_PATH: to_json(extraction_schema()),
        HOLDOUT_TEXTS_SCHEMA: to_json(privacy_texts_schema()),
        HOLDOUT_ACCOUNTS: to_json(
            {"accounts": [account_json(data) for data in holdout.dataset.professionals]}
        ),
    }
    text_items: list[Json] = []
    for trade, cases in holdout.texts.items():
        extras[f"{HOLDOUT_TEXTS_DIR}/{trade.value}.json"] = to_json(
            {
                "schema_version": PRIVACY_TEXTS_SCHEMA_VERSION,
                "professional": trade.value,
                "cases": [case.as_json(trade) for case in cases],
            },
        )
        text_items += [item for case in cases for item in case.personal]
    pdf_items = [item for doc in rendered for item in _personal(doc.truth)]
    texts = sum(len(cases) for cases in holdout.texts.values())
    return LotOutput(
        lot=HOLDOUT,
        dataset=holdout.dataset,
        rendered=rendered,
        extras=extras,
        header={
            "texts_schema_version": PRIVACY_TEXTS_SCHEMA_VERSION,
            "purpose": (
                "Lote de reserva para medir RNF-17 (docs/04-evaluacion-ia.md §4.2): otra "
                "semilla y no se usa para ajustar las reglas de la seudonimización."
            ),
        },
        privacy={
            "pdfs": _personal_summary(pdf_items),
            "texts": {"cases": texts, **_personal_summary(text_items)},
            "unregistered_names": _unregistered_names(pdf_items) + _unregistered_names(text_items),
        },
    )


def purchases_output(purchases: PurchasesDataset, rendered: list[RenderedDocument]) -> LotOutput:
    """El lote de compras: documentos de proveedores, sus cuentas y los pares repetidos."""
    return LotOutput(
        lot=PURCHASES,
        dataset=purchases.dataset,
        rendered=rendered,
        extras={
            SCHEMA_PATH: to_json(extraction_schema()),
            f"{PURCHASES.evals_dir}/accounts.json": to_json(
                {"accounts": [account_json(data) for data in purchases.dataset.professionals]}
            ),
        },
        header={
            "purpose": (
                "Documentos de proveedores para medir «cero compras guardadas como ventas» "
                "(RN-14) y las fugas de sus datos (RNF-17); docs/04-evaluacion-ia.md §4.8."
            ),
            "duplicates": [
                [f"{PURCHASES.id_prefix}{doc_id}" for doc_id in pair]
                for pair in purchases.duplicates
            ],
        },
        privacy=_personal_summary(item for doc in rendered for item in _personal(doc.truth)),
    )


def _personal(truth: Json) -> list[Json]:
    items = truth["personal_data"]
    if not isinstance(items, list):
        raise TypeError("personal_data tiene que ser una lista.")
    return items


def _unregistered_names(items: Iterable[Json]) -> int:
    return sum(1 for item in items if item["kind"] == "nombre" and not item["registered"])


def _personal_summary(items: Iterable[Json]) -> Json:
    """Ocurrencias de datos personales por titular y tipo, y nombres no registrados."""
    found = list(items)
    return {
        "occurrences": len(found),
        "registered": sum(1 for item in found if item["registered"]),
        "by_holder": _counts(str(item["holder"]) for item in found),
        "by_kind": _counts(str(item["kind"]) for item in found),
        "unregistered_names": _unregistered_names(found),
    }


# ------------------------------------------------------------------ manifiesto


def lot_manifest(out: LotOutput) -> Json:
    """Huellas de cada fichero y del conjunto, con un resumen de lo generado."""
    files = _file_entries(out.rendered, out.extras)
    dataset = out.dataset
    return {
        "schema_version": SCHEMA_VERSION,
        **out.header,
        "lot": out.lot.name,
        "seed": dataset.seed,
        "period": {
            "start": dataset.period_start.isoformat(),
            "end": dataset.period_end.isoformat(),
        },
        "generator_versions": {name: version(name) for name in _VERSIONED},
        "fingerprints": _FINGERPRINTS,
        "dataset_sha256": dataset_digest(files),
        "summary": {**summary(out.rendered), "personal_data": out.privacy},
        "files": files,
    }


def manifest(dataset: SyntheticDataset, rendered: Iterable[RenderedDocument]) -> Json:
    """El manifiesto del lote de ajuste."""
    return lot_manifest(main_output(dataset, list(rendered)))


def dataset_digest(files: Iterable[dict[str, Any]]) -> str:
    """SHA-256 de las líneas «sha256  ruta» de los ficheros, en el orden dado."""
    lines = "".join(f"{entry['sha256']}  {entry['path']}\n" for entry in files)
    return sha256(lines.encode("utf-8"))


_FINGERPRINTS = {
    "sha256": "SHA-256 de los bytes del fichero.",
    "content_sha256": (
        "SHA-256 del PDF completo en forma canónica: flujos Flate descomprimidos, datos "
        "de las imágenes JPEG sustituidos por un marcador, sin /Length ni desplazamientos "
        "de la tabla de referencias. No depende de zlib ni de libjpeg; los píxeles de los "
        "escaneados se comparan aparte."
    ),
    "dataset_sha256": "SHA-256 de las líneas «sha256  ruta» de todos los ficheros, en orden.",
}


def _file_entries(
    documents: Iterable[RenderedDocument], extras: dict[str, bytes]
) -> list[dict[str, str | int]]:
    files: list[dict[str, str | int]] = []
    for item in documents:
        files.append(
            {
                "path": item.pdf_path,
                "sha256": sha256(item.pdf),
                "content_sha256": content_fingerprint(item.pdf),
                "bytes": len(item.pdf),
            },
        )
        files.append(
            {
                "path": item.json_path,
                "sha256": sha256(item.json_bytes),
                "bytes": len(item.json_bytes),
            },
        )
    for path, data in extras.items():
        files.append({"path": path, "sha256": sha256(data), "bytes": len(data)})
    files.sort(key=lambda entry: str(entry["path"]))
    return files


def summary(rendered: Iterable[RenderedDocument]) -> Json:
    """Cifras por profesional: tipos, maquetaciones, escaneados, errores, trampas y tamaño."""
    groups: dict[str, list[RenderedDocument]] = {}
    for item in rendered:
        groups.setdefault(item.spec.trade.value, []).append(item)
    professionals: Json = {}
    for trade, items in groups.items():
        specs = [item.spec for item in items]
        professionals[trade] = {
            "documents": len(specs),
            "by_type": _counts(spec.document_type.value for spec in specs),
            "by_layout": _counts(spec.layout.value for spec in specs),
            "scanned": sum(spec.scanned for spec in specs),
            "seeded_errors": _counts(s.seeded_error.value for s in specs if s.seeded_error),
            "traps": _counts(_trap_label(s) for s in specs if s.trap is not None),
            "bytes": sum(len(item.pdf) for item in items),
        }
    total = sum(len(item.pdf) for items in groups.values() for item in items)
    return {"professionals": professionals, "samples_bytes": total}


def _trap_label(spec: DocumentSpec) -> str:
    """La técnica de la trampa; la del escaneado aparte, porque se lee por OCR."""
    if spec.trap is None:
        raise AssertionError("Solo se etiqueta un documento trampa.")
    suffix = "_escaneado" if spec.scanned else ""
    return f"{spec.trap.technique.value}{suffix}"


def _counts(values: Iterable[str]) -> dict[str, int]:
    return dict(sorted(Counter(values).items()))


# ------------------------------------------------------------------ escritura


def lot_files(out: LotOutput) -> dict[str, bytes]:
    """Todos los ficheros del lote, por ruta relativa a la raíz."""
    files: dict[str, bytes] = {}
    for item in out.rendered:
        files[item.pdf_path] = item.pdf
        files[item.json_path] = item.json_bytes
    files |= out.extras
    files[out.lot.manifest] = to_json(lot_manifest(out))
    return files


def files_to_write(dataset: SyntheticDataset, rendered: list[RenderedDocument]) -> dict[str, bytes]:
    """Los ficheros del lote de ajuste."""
    return lot_files(main_output(dataset, rendered))


def write_lot(root: Path, out: LotOutput) -> None:
    """Escribe un lote y borra los ficheros generados que ya no se generan."""
    _write(root, lot_files(out), out.owned(root))


def write(root: Path, files: dict[str, bytes], trades: Iterable[str]) -> None:
    """Escribe la salida del lote de ajuste y borra los ``doc-*`` que ya no se generan."""
    owned = [
        (root / folder / trade, pattern)
        for trade in trades
        for folder, pattern in ((SAMPLES_DIR, "doc-*.pdf"), (EVALS_DIR, "doc-*.json"))
    ]
    _write(root, files, owned)


def _write(root: Path, files: dict[str, bytes], owned: Iterable[tuple[Path, str]]) -> None:
    for folder, pattern in owned:
        if folder.is_dir():
            for stale in folder.glob(pattern):
                if stale.relative_to(root).as_posix() not in files:
                    stale.unlink()
    for relative, data in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


# ------------------------------------------------------------------ comprobación


def check(root: Path, dataset: SyntheticDataset, rendered: list[RenderedDocument]) -> list[str]:
    """Diferencias del lote de ajuste con lo que hay en disco (``check_lot``)."""
    return check_lot(root, main_output(dataset, rendered))


def check_lot(root: Path, out: LotOutput) -> list[str]:
    """Diferencias entre lo regenerado y lo que hay en disco, comparando lo que es estable.

    - El manifiesto: la misma cabecera (versiones del esquema, lote, semilla, periodo y
      versiones del generador); el resumen, igual salvo los bytes, que tienen que ser los
      de disco; el mismo conjunto de rutas que lo regenerado; y su ``dataset_sha256``
      coherente.
    - Cada fichero en disco coincide con el ``sha256`` y los ``bytes`` del manifiesto, y
      no sobra ningún fichero generado sin entrada.
    - Los JSON, los esquemas, los textos y las cuentas, byte a byte con lo regenerado.
    - Cada PDF, por el ``content_sha256`` de los bytes de disco: el fichero entero en
      forma canónica, con la estructura validada (``content_fingerprint``).
    - Los escaneados, además, por sus metadatos, por la fuente que declaran (el
      ``content_sha256`` del vectorial que se rasterizó) y por la imagen de cada
      página, comparada con la regenerada (``scan_differences``).
    """
    manifest_path = root / out.lot.manifest
    if not manifest_path.is_file():
        return [f"{out.lot.manifest}: falta en disco"]
    stored = json.loads(manifest_path.read_text(encoding="utf-8"))
    expected = lot_manifest(out)
    problems = _manifest_header_problems(out.lot.manifest, stored, expected)
    entries = {entry["path"]: entry for entry in stored.get("files", [])}
    regenerated = {str(entry["path"]): entry for entry in _file_entries(out.rendered, out.extras)}
    problems += [f"{path}: no está en el manifiesto" for path in regenerated if path not in entries]
    problems += [
        f"{path}: está en el manifiesto pero no se regenera"
        for path in entries
        if path not in regenerated
    ]
    problems += _disk_problems(root, out, stored, entries)
    by_path = {item.pdf_path: item for item in out.rendered}
    by_path |= {item.json_path: item for item in out.rendered}
    for path, entry in regenerated.items():
        old = entries.get(path)
        on_disk = root / path
        if old is None or not on_disk.is_file():
            continue
        key = "content_sha256" if "content_sha256" in entry else "sha256"
        if old.get(key) != entry[key]:
            problems.append(f"{path}: {key} distinto del versionado")
        item = by_path.get(path)
        if item is None:
            if on_disk.read_bytes() != out.extras[path]:
                problems.append(f"{path}: no coincide con el regenerado")
        elif path == item.json_path:
            if on_disk.read_bytes() != item.json_bytes:
                problems.append(f"{path}: no coincide con el JSON regenerado")
        else:
            problems += [f"{path}: {problem}" for problem in _pdf_problems(on_disk, item)]
    return problems


_NOT_HEADER = frozenset({"files", "summary", "dataset_sha256"})


def _manifest_header_problems(name: str, stored: Json, expected: Json) -> list[str]:
    keys = sorted((stored.keys() | expected.keys()) - _NOT_HEADER)
    problems = [
        f"{name}: {key} distinto del regenerado"
        for key in keys
        if stored.get(key) != expected.get(key)
    ]
    if _without_bytes(stored.get("summary")) != _without_bytes(expected["summary"]):
        problems.append(f"{name}: summary distinto del regenerado")
    files = stored.get("files")
    if not isinstance(files, list):
        return [*problems, f"{name}: sin lista de ficheros"]
    if dataset_digest(files) != stored.get("dataset_sha256"):
        problems.append(f"{name}: dataset_sha256 no corresponde a sus ficheros")
    return problems


def _without_bytes(value: object) -> object:
    """El resumen sin los tamaños, que dependen de la zlib y del JPEG de la máquina."""
    if isinstance(value, dict):
        return {k: _without_bytes(v) for k, v in value.items() if k not in _BYTE_KEYS}
    return value


_BYTE_KEYS = frozenset({"bytes", "samples_bytes"})


def _disk_problems(
    root: Path,
    out: LotOutput,
    stored: Json,
    entries: dict[str, dict[str, object]],
) -> list[str]:
    """Cada entrada del manifiesto está en disco con su huella y su tamaño; no sobra nada."""
    problems: list[str] = []
    sizes: dict[str, int] = {}
    for path, entry in entries.items():
        on_disk = root / path
        if not on_disk.is_file():
            problems.append(f"{path}: falta en disco")
            continue
        data = on_disk.read_bytes()
        sizes[path] = len(data)
        if sha256(data) != entry["sha256"]:
            problems.append(f"{path}: el fichero no coincide con su sha256 del manifiesto")
        elif len(data) != entry.get("bytes"):
            problems.append(f"{path}: el tamaño no coincide con el del manifiesto")
    for folder, pattern in out.owned(root):
        for stray in sorted(folder.glob(pattern)) if folder.is_dir() else []:
            relative = stray.relative_to(root).as_posix()
            if relative not in entries:
                problems.append(f"{relative}: sobra en disco, no está en el manifiesto")
    prefix = f"{out.lot.samples_dir}/"
    total = sum(size for path, size in sizes.items() if path.startswith(prefix))
    summary_ = stored.get("summary")
    if not isinstance(summary_, dict) or summary_.get("samples_bytes") != total:
        problems.append(f"{out.lot.manifest}: samples_bytes no es la suma de los PDF en disco")
    return problems


def _pdf_problems(on_disk: Path, item: RenderedDocument) -> list[str]:
    """Liga el PDF de disco con el regenerado, sin depender de zlib ni de libjpeg."""
    data = on_disk.read_bytes()
    try:
        fingerprint = content_fingerprint(data)
    except PdfStructureError as error:
        return [f"estructura de PDF no admitida: {error}"]
    problems = []
    if fingerprint != content_fingerprint(item.pdf):
        problems.append("el contenido del PDF en disco no es el regenerado")
    if not item.spec.scanned:
        return problems
    if (metadata := scan_metadata(data)) != (expected := scan_metadata(item.pdf)):
        changed = sorted(
            k for k in metadata.keys() | expected.keys() if metadata.get(k) != expected.get(k)
        )
        problems.append(f"metadatos distintos de los regenerados: {', '.join(changed)}")
    if scan_source(data) != content_fingerprint(item.source_pdf):
        problems.append("el escaneado no declara como fuente el PDF vectorial regenerado")
    return problems + scan_differences(item.pdf, data)
