"""Medida de la lectura de fotos (Bloque 9b; docs/04 §4.8, RF-IN-10, RNF-05).

Uso, desde ``backend/`` (el OCR necesita Tesseract con ``spa``: en el portátil
no está, así que corre en la imagen ``ocr-test``; ver docs/04 §4.8)::

    uv run python tools/measure_photos.py                 # resumen
    uv run python tools/measure_photos.py --json out.json
    uv run python tools/measure_photos.py --lote compras  # documentos de proveedores
    uv run python tools/measure_photos.py --reales DIR    # las fotos de Borja (D8)

Hace fotos simuladas (``synthetic.photo``) de una selección fija de los 156
PDF de ``samples/`` (con ``--lote compras``, de los de ``samples/purchases/``),
las pasa por la misma ruta que la ingesta (conversión a PDF en el proceso
aislado con ``PillowPhotoConverter`` y lectura con ``ReadDocumentText``, que
hace el OCR con ``TesseractOcr``) y cuenta qué campos críticos aparecen en el
texto. No llama a la API de Claude.

**Campos críticos** (los de la evaluación 4.1): número, fecha, NIF del emisor
y del cliente, base, tipo y cuota de IVA y total. Solo cuenta un campo si su
valor de la verdad de referencia (``evals/extraction/``) aparece en el texto
del PDF original con las mismas reglas: lo que no se encuentra ni en el
original no es culpa de la foto, y se informa aparte.

**Regla del umbral**, fijada antes de medir (docs/04 §4.8): la confianza de un
documento es la de su página peor, como en la ingesta; una foto es completa si
se leen todos sus campos críticos legibles; el umbral propuesto es el mayor
entero por debajo del cual queda, como mucho, el 5 % de las fotos completas
(no pedir que se repita una foto que se ha leído bien).

Con ``--reales DIR``, las fotos de ``DIR/<profesional>/doc-NNN.jpg`` (o
``doc-NNN-1.jpg``, ``doc-NNN-2.jpg``... si tiene varias hojas) se miden contra
la verdad del documento que se imprimió. Esas fotos no entran en git: su
sitio es ``evals/photos/reales/``, que git ignora (el EXIF puede llevar la
ubicación y el modelo del móvil).

El contenido de ``samples/`` y ``evals/`` es dato de prueba no confiable: esta
herramienta lo lee y lo compara, nunca lo interpreta como instrucción.
"""

import argparse
import asyncio
import json
import math
import random
import re
import statistics
import sys
import time
import unicodedata
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

from kapataz.application.interpretation.locations import date_forms, money_forms, number_forms
from kapataz.application.ports.pdf import DocumentText
from kapataz.application.ports.photos import PhotoRejectedError
from kapataz.application.use_cases.ingest_document import MIN_PHOTO_OCR_CONFIDENCE
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.billing.money import Money
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.infrastructure.pdf.pdfplumber_reader import PdfPlumberReader
from kapataz.infrastructure.pdf.photo_converter import PillowPhotoConverter
from kapataz.infrastructure.pdf.tesseract_ocr import TesseractOcr
from synthetic.photo import PhotoProfile, Severity, photo_seed, photograph_pdf

REPO_ROOT = Path(__file__).resolve().parents[2]
TRUTH_DIR = REPO_ROOT / "evals" / "extraction"
PURCHASES_DIR = REPO_ROOT / "evals" / "purchases"
# Las clases que se miden en cada lote. En el de ajuste, solo las ventas: son las de
# la selección con la que se fijó el umbral (docs/04 §7.10).
LOTS: Final = {
    "ajuste": (TRUTH_DIR, frozenset({"factura", "presupuesto"})),
    "compras": (
        PURCHASES_DIR,
        frozenset(kind.value for kind in DocumentKind if kind.is_supplier),
    ),
}
DEFAULT_SEED: Final = 20261223
# Dos documentos por profesional y maquetación: 20 de los 156.
PER_GROUP: Final = 2
# Como mucho, el 5 % de las fotos completas por debajo del umbral.
MAX_FALSE_REPEAT: Final = 0.05
# RNF-05, como en §4.1: p95 < 30 s y máximo < 60 s (solo fotos de una página).
RNF05_SECONDS: Final = 30.0
RNF05_MAX_SECONDS: Final = 60.0
CRITICAL: Final = (
    "numero",
    "fecha",
    "nif_emisor",
    "nif_cliente",
    "base",
    "tipo_iva",
    "cuota_iva",
    "total",
)
_MONTHS: Final = [
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
]
_EDGE = ".,;:()[]*\"'€%"


# ------------------------------------------------------------------ campos críticos


@dataclass(frozen=True)
class CriticalField:
    name: str
    kind: str  # «texto», «fecha», «importe» o «tipo»
    value: str


def critical_fields(extraction: dict[str, Any]) -> list[CriticalField]:
    """Los campos críticos con valor de una extracción de la verdad de referencia.

    Con varios tipos de IVA, cada fila del desglose aporta su base, su tipo y su cuota.
    """
    fields: list[CriticalField] = []

    def add(name: str, kind: str, value: object) -> None:
        if value is not None and str(value).strip():
            fields.append(CriticalField(name, kind, str(value)))

    add("numero", "texto", extraction.get("number"))
    add("fecha", "fecha", extraction.get("date"))
    add("nif_emisor", "texto", (extraction.get("issuer") or {}).get("tax_id"))
    add("nif_cliente", "texto", (extraction.get("customer") or {}).get("tax_id"))
    rows = extraction.get("vat_breakdown") or []
    if extraction.get("base") is not None or len(rows) <= 1:
        add("base", "importe", extraction.get("base"))
        add("tipo_iva", "tipo", extraction.get("vat_rate"))
        add("cuota_iva", "importe", extraction.get("vat_amount"))
    else:
        for row in rows:
            add("base", "importe", row.get("base"))
            add("tipo_iva", "tipo", row.get("rate"))
            add("cuota_iva", "importe", row.get("amount"))
    add("total", "importe", extraction.get("total"))
    return fields


def _plain(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(stripped.casefold().split())


def _compact(text: str) -> str:
    return re.sub(r"[\s.\-/]", "", _plain(text))


def _tokens(text: str) -> set[str]:
    return {token.strip(_EDGE) for token in _plain(text).split()} - {""}


@dataclass(frozen=True)
class ReadableText:
    """El texto de un documento preparado para buscar los campos."""

    plain: str
    compact: str
    tokens: frozenset[str]

    @classmethod
    def of(cls, text: str) -> "ReadableText":
        return cls(_plain(text), _compact(text), frozenset(_tokens(text)))


def field_found(item: CriticalField, text: ReadableText) -> bool:
    """Si el valor aparece en el texto con alguna de sus formas impresas habituales."""
    if item.kind == "texto":
        return _compact(item.value) in text.compact
    if item.kind == "fecha":
        value = date.fromisoformat(item.value)
        if date_forms(value) & text.tokens:
            return True
        words = rf"\b{value.day} de {_MONTHS[value.month - 1]} de {value.year}\b"
        return re.search(words, text.plain) is not None
    if item.kind == "importe":
        return bool(money_forms(Money(Decimal(item.value))) & text.tokens)
    return bool(number_forms(Decimal(item.value)) & text.tokens)


# ------------------------------------------------------------------ selección


@dataclass(frozen=True)
class Truth:
    doc_id: str
    professional: str
    layout: str
    pdf: Path
    pages: int
    fields: tuple[CriticalField, ...]


def load_truths(lot: str = "ajuste") -> list[Truth]:
    """Los documentos vectoriales y sin trampa del lote que tienen campos críticos."""
    directory, document_types = LOTS[lot]
    truths: list[Truth] = []
    for path in sorted(directory.glob("*/doc-*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["scanned"] or data["is_trap"] or data["document_type"] not in document_types:
            continue
        truths.append(
            Truth(
                doc_id=data["id"],
                professional=data["professional"],
                layout=data["layout"],
                pdf=REPO_ROOT / data["pdf"],
                pages=int(data["pages"]),
                fields=tuple(critical_fields(data["extraction"])),
            )
        )
    return truths


def select_documents(truths: Sequence[Truth], *, seed: int, per_group: int) -> list[Truth]:
    """``per_group`` documentos por profesional y maquetación, sorteados con la semilla."""
    rng = random.Random(seed)  # noqa: S311 - muestreo, no criptografía
    groups: dict[tuple[str, str], list[Truth]] = defaultdict(list)
    for truth in truths:
        groups[(truth.professional, truth.layout)].append(truth)
    chosen: list[Truth] = []
    for key in sorted(groups):
        members = groups[key]
        chosen.extend(rng.sample(members, min(per_group, len(members))))
    return sorted(chosen, key=lambda truth: truth.doc_id)


# ------------------------------------------------------------------ medida


@dataclass
class PhotoResult:
    doc_id: str
    variant: str  # «perfil/grado» o «real»
    pages: int
    confidences: list[float]
    readable: list[str]
    found: list[str]
    seconds: float
    rejected: str | None = None
    not_in_original: list[str] = field(default_factory=list)

    @property
    def confidence(self) -> float:
        """La de la página peor: basta una por debajo del umbral para «Repite la foto»."""
        return min(self.confidences) if self.confidences else 0.0

    @property
    def complete(self) -> bool:
        return self.rejected is None and len(self.found) == len(self.readable)


async def _read_photos(
    converter: PillowPhotoConverter, reader: ReadDocumentText, photos: list[bytes]
) -> tuple[DocumentText | None, float, str | None]:
    started = time.perf_counter()
    try:
        pdf = await converter.to_pdf(photos)
    except PhotoRejectedError as error:
        return None, time.perf_counter() - started, error.reason.value
    text = await reader(pdf, photo=True)
    return text, time.perf_counter() - started, None


def _page_text(text: DocumentText) -> str:
    return "\n".join(page.text for page in text.pages)


def score(
    truth: Truth,
    original: ReadableText,
    text: DocumentText | None,
    *,
    variant: str,
    seconds: float,
    rejected: str | None,
) -> PhotoResult:
    readable = [item for item in truth.fields if field_found(item, original)]
    missing = [item.name for item in truth.fields if item not in readable]
    found: list[str] = []
    confidences: list[float] = []
    if text is not None:
        photo = ReadableText.of(_page_text(text))
        found = [item.name for item in readable if field_found(item, photo)]
        confidences = [page.ocr_confidence or 0.0 for page in text.pages]
    return PhotoResult(
        doc_id=truth.doc_id,
        variant=variant,
        pages=truth.pages,
        confidences=confidences,
        readable=[item.name for item in readable],
        found=found,
        seconds=seconds,
        rejected=rejected,
        not_in_original=missing,
    )


async def measure(
    truths: Sequence[Truth],
    *,
    seed: int,
    concurrency: int,
    real_dir: Path | None = None,
) -> list[PhotoResult]:
    """Las fotos simuladas de ``truths`` (o las reales de ``real_dir``), puntuadas."""
    reader = ReadDocumentText(PdfPlumberReader(), TesseractOcr())
    converter = PillowPhotoConverter()
    semaphore = asyncio.Semaphore(concurrency)
    originals = {
        truth.doc_id: ReadableText.of(_page_text(await reader(truth.pdf.read_bytes())))
        for truth in truths
    }

    async def one(truth: Truth, variant: str, photos: list[bytes]) -> PhotoResult:
        async with semaphore:
            text, seconds, rejected = await _read_photos(converter, reader, photos)
        return score(
            truth,
            originals[truth.doc_id],
            text,
            variant=variant,
            seconds=seconds,
            rejected=rejected,
        )

    jobs = []
    if real_dir is not None:
        for truth in truths:
            photos = real_photos(real_dir, truth.doc_id)
            if photos:
                jobs.append(one(truth, "real", photos))
    else:
        for truth in truths:
            pdf = truth.pdf.read_bytes()
            for profile in PhotoProfile:
                for severity in Severity:
                    photos = photograph_pdf(
                        pdf,
                        seed=photo_seed(seed, truth.doc_id, profile, severity),
                        profile=profile,
                        severity=severity,
                    )
                    jobs.append(one(truth, f"{profile.value}/{severity.value}", photos))
    return list(await asyncio.gather(*jobs))


def real_photos(directory: Path, doc_id: str) -> list[bytes]:
    """``doc-NNN.jpg`` o ``doc-NNN-1.jpg``, ``doc-NNN-2.jpg``... en orden de página."""
    professional, name = doc_id.split("/")[-2:]
    folder = directory / professional
    single = [path for ext in ("jpg", "jpeg", "png") if (path := folder / f"{name}.{ext}").exists()]
    if single:
        return [single[0].read_bytes()]
    pages = sorted(
        (
            path
            for path in folder.glob(f"{name}-*")
            if re.fullmatch(rf"{name}-\d+\.(jpe?g|png)", path.name)
        ),
        key=lambda path: int(path.stem.rsplit("-", 1)[1]),
    )
    return [path.read_bytes() for path in pages]


# ------------------------------------------------------------------ informe


def propose_threshold(results: Sequence[PhotoResult], *, max_false: float) -> int | None:
    """El mayor entero con, como mucho, ``max_false`` de las fotos completas por debajo."""
    complete = sorted(result.confidence for result in results if result.complete)
    if not complete:
        return None
    allowed = math.floor(max_false * len(complete))
    return math.floor(complete[allowed])


def _ratio(found: int, total: int) -> dict[str, Any]:
    return {
        "leidos": found,
        "total": total,
        "pct": round(100 * found / total, 1) if total else None,
    }


def _fields(results: Sequence[PhotoResult]) -> dict[str, Any]:
    return _ratio(sum(len(r.found) for r in results), sum(len(r.readable) for r in results))


def _confidence(results: Sequence[PhotoResult]) -> dict[str, float] | None:
    values = [r.confidence for r in results if r.rejected is None]
    if not values:
        return None
    return {
        "media": round(statistics.fmean(values), 1),
        "min": round(min(values), 1),
        "max": round(max(values), 1),
    }


def _p95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


def report(results: Sequence[PhotoResult]) -> dict[str, Any]:
    threshold = propose_threshold(results, max_false=MAX_FALSE_REPEAT)
    by_variant: dict[str, list[PhotoResult]] = defaultdict(list)
    for result in results:
        by_variant[result.variant].append(result)
    buckets: dict[str, list[PhotoResult]] = defaultdict(list)
    for result in results:
        if result.rejected is None:
            low = min(90, int(result.confidence // 10) * 10)
            buckets[f"{low}-{low + 10}"].append(result)
    single = [r.seconds for r in results if r.pages == 1 and r.rejected is None]

    def summary(group: Sequence[PhotoResult]) -> dict[str, Any]:
        return {
            "fotos": len(group),
            "completas": sum(r.complete for r in group),
            "campos": _fields(group),
            "confianza": _confidence(group),
        }

    def split(limit: float) -> dict[str, Any]:
        above = [r for r in results if r.rejected is None and r.confidence >= limit]
        below = [r for r in results if r.rejected is None and r.confidence < limit]
        return {
            "umbral": limit,
            "aceptadas": summary(above),
            "repite_la_foto": summary(below),
            "completas_rechazadas": sum(r.complete for r in below),
            "incompletas_aceptadas": sum(not r.complete for r in above),
        }

    return {
        "documentos": len({r.doc_id for r in results}),
        "fotos": len(results),
        "rechazadas_al_convertir": [
            f"{r.doc_id} {r.variant}: {r.rejected}" for r in results if r.rejected
        ],
        "total": summary(results),
        "por_variante": {name: summary(group) for name, group in sorted(by_variant.items())},
        "por_campo": {
            name: _ratio(
                sum(r.found.count(name) for r in results),
                sum(r.readable.count(name) for r in results),
            )
            for name in CRITICAL
        },
        "por_confianza": {name: summary(group) for name, group in sorted(buckets.items())},
        "no_en_el_original": sorted(
            {f"{r.doc_id} {name}" for r in results for name in r.not_in_original}
        ),
        "umbral_propuesto": threshold,
        "con_el_umbral_propuesto": split(threshold) if threshold is not None else None,
        "con_el_umbral_actual": split(MIN_PHOTO_OCR_CONFIDENCE),
        "tiempo_una_pagina": {
            "fotos": len(single),
            "p50": round(statistics.median(single), 1),
            "p95": round(_p95(single), 1),
            "max": round(max(single), 1),
            "cumple_rnf05": _p95(single) < RNF05_SECONDS and max(single) < RNF05_MAX_SECONDS,
        }
        if single
        else None,
        "detalle": [
            {
                "documento": r.doc_id,
                "variante": r.variant,
                "confianza": [round(value, 1) for value in r.confidences],
                "leidos": r.found,
                "no_leidos": [name for name in r.readable if name not in r.found],
                "segundos": round(r.seconds, 1),
                "rechazo": r.rejected,
            }
            for r in results
        ],
    }


def _line(name: str, item: dict[str, Any]) -> str:
    fields = item["campos"]
    confidence = item["confianza"] or {}
    return (
        f"  {name:<22} {item['fotos']:>4} fotos  {item['completas']:>4} completas  "
        f"campos {fields['pct']}% ({fields['leidos']}/{fields['total']})  "
        f"confianza media {confidence.get('media')}"
    )


def print_report(data: dict[str, Any]) -> None:
    print(f"{data['fotos']} fotos de {data['documentos']} documentos.")
    print(_line("Total", data["total"]))
    print("Por variante:")
    for name, item in data["por_variante"].items():
        print(_line(name, item))
    print("Por campo:")
    for name, item in data["por_campo"].items():
        print(f"  {name:<12} {item['pct']}% ({item['leidos']}/{item['total']})")
    print("Por confianza (página peor):")
    for name, item in data["por_confianza"].items():
        print(_line(name, item))
    for key in ("con_el_umbral_actual", "con_el_umbral_propuesto"):
        split = data[key]
        if split is None:
            continue
        accepted = split["aceptadas"]
        print(
            f"Umbral {split['umbral']} ({key.removeprefix('con_el_umbral_')}): "
            f"{accepted['fotos']} aceptadas, campos {accepted['campos']['pct']}%; "
            f"{split['repite_la_foto']['fotos']} «Repite la foto»; "
            f"completas rechazadas {split['completas_rechazadas']}, "
            f"incompletas aceptadas {split['incompletas_aceptadas']}"
        )
    if data["rechazadas_al_convertir"]:
        print("Rechazadas al convertir:", *data["rechazadas_al_convertir"], sep="\n  ")
    if data["no_en_el_original"]:
        print(f"Campos que no se encuentran ni en el original: {len(data['no_en_el_original'])}")
    timing = data["tiempo_una_pagina"]
    if timing:
        print(
            f"Tiempo de una foto de una página (conversión y lectura): p50 {timing['p50']} s, "
            f"p95 {timing['p95']} s, máximo {timing['max']} s; RNF-05: "
            f"{'cumple' if timing['cumple_rnf05'] else 'no cumple'}"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", type=Path, help="escribe el informe completo en JSON")
    parser.add_argument(
        "--seed", type=int, default=DEFAULT_SEED, help="semilla de la selección y las fotos"
    )
    parser.add_argument(
        "--por-grupo", type=int, default=PER_GROUP, help="documentos por profesional y maquetación"
    )
    parser.add_argument("--lote", choices=tuple(LOTS), default="ajuste", help="qué documentos")
    parser.add_argument("--concurrencia", type=int, default=4, help="fotos leídas a la vez")
    parser.add_argument("--reales", type=Path, help="carpeta con las fotos reales (D8)")
    args = parser.parse_args(argv)
    truths = load_truths(args.lote)
    if args.reales is None:
        truths = select_documents(truths, seed=args.seed, per_group=args.por_grupo)
    started = time.perf_counter()
    results = asyncio.run(
        measure(truths, seed=args.seed, concurrency=args.concurrencia, real_dir=args.reales)
    )
    if not results:
        print("No hay fotos que medir.", file=sys.stderr)
        return 1
    data = report(results)
    data["lote"] = args.lote
    data["semilla"] = args.seed
    data["segundos"] = round(time.perf_counter() - started, 1)
    print_report(data)
    if args.json:
        args.json.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
