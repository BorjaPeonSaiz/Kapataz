"""Medición preliminar de la lectura de PDF y de la seudonimización (Bloque 4, RNF-05, RNF-17).

Uso, desde ``backend/`` (el OCR necesita Tesseract con el idioma ``spa``)::

    uv run python tools/measure_ingestion.py              # resumen
    uv run python tools/measure_ingestion.py --json out.json
    uv run python tools/measure_ingestion.py --detalle    # cita los valores que se escapan

Lee los 156 PDF de ``samples/`` con ``PdfPlumberReader`` y ``TesseractOcr``,
seudonimiza su texto con ``PresidioPseudonymizer`` y cruza el resultado con la
verdad de referencia de ``evals/extraction/``. No llama a la API de Claude.

Dos escenarios de diccionario de la cuenta, construidos desde la verdad de
referencia de cada profesional:

- ``clientes_registrados``: el profesional (nombre, nombre comercial, NIF,
  domicilio, email, teléfono e IBAN) y todos los clientes de sus documentos.
  Los proveedores, contratistas y firmantes quedan como no registrados.
- ``solo_profesional``: la primera importación, cuando la cuenta solo tiene los
  datos del profesional. Los clientes también son no registrados.

Un dato cuenta como fuga si aparece en lo seudonimizado. Solo se cuentan los
que aparecen en el texto leído (sin tildes, mayúsculas ni espacios de más);
los que no aparecen (texto partido entre líneas, maquetación solapada o error
del OCR) se informan aparte. Es la medición preliminar del Bloque 4; la oficial
llega con la evaluación de extracción (docs/04-evaluacion-ia.md).

El contenido de ``samples/`` y ``evals/`` es dato de prueba no confiable: esta
herramienta lo lee y lo compara, nunca lo interpreta como instrucción.
"""

import argparse
import asyncio
import json
import re
import statistics
import sys
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kapataz.application.ports.pdf import PdfRejectedError
from kapataz.application.ports.pseudonymizer import (
    AccountDictionary,
    AliasTable,
    KnownParty,
    PartyRole,
)
from kapataz.application.use_cases.read_document_text import DocumentText, ReadDocumentText
from kapataz.infrastructure.pdf.pdfplumber_reader import PdfPlumberReader
from kapataz.infrastructure.pdf.tesseract_ocr import TesseractOcr
from kapataz.infrastructure.privacy.presidio_pseudonymizer import PresidioPseudonymizer

REPO_ROOT = Path(__file__).resolve().parents[2]
TRUTH_DIR = REPO_ROOT / "evals" / "extraction"
IDENTIFIER_KINDS = ("nif", "email", "telefono", "iban")
# Palabras de un nombre que no lo identifican: para la medida estricta por palabras.
_NAME_FILLER = frozenset(
    {"comunidad", "propietarios", "vecinos", "de", "del", "la", "las", "los", "y", "el"}
)


def _norm(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(plain.casefold().split())


def _compact(text: str) -> str:
    return re.sub(r"[\s.\-]", "", text).upper()


def _present(value: str, kind: str, text: str) -> bool:
    if kind in {"nif", "telefono", "iban"}:
        return _compact(value) in _compact(text)
    if kind == "email":
        # El OCR deforma la «@» («garridoScorreo.example»): basta con la parte
        # local para que el email identifique a alguien.
        local = value.split("@", 1)[0]
        if len(local) >= 6 and _norm(local) in _norm(text):  # noqa: PLR2004
            return True
    return _norm(value) in _norm(text)


def _remaining_tokens(name: str, output: str) -> list[str]:
    words = [
        word
        for word in re.findall(r"[^\W\d_]+", _norm(name))
        if len(word) >= 4 and word not in _NAME_FILLER  # noqa: PLR2004
    ]
    normalized = _norm(output)
    return [word for word in words if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", normalized)]


@dataclass
class Truth:
    doc_id: str
    professional: str
    pdf: Path
    scanned: bool
    issuer: dict[str, Any]
    customer: dict[str, Any]
    personal: list[tuple[str, str]]
    concepts: list[str]


def _load_truths() -> list[Truth]:
    truths: list[Truth] = []
    for path in sorted(TRUTH_DIR.glob("*/doc-*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        extraction = data.get("extraction") or {}
        truths.append(
            Truth(
                doc_id=data["id"],
                professional=data["professional"],
                pdf=REPO_ROOT / data["pdf"],
                scanned=bool(data["scanned"]),
                issuer=extraction.get("issuer") or {},
                customer=extraction.get("customer") or {},
                personal=[(item["kind"], item["value"]) for item in data["personal_data"]],
                concepts=[line["concept"] for line in extraction.get("lines") or []],
            )
        )
    return truths


@dataclass
class Account:
    professional: KnownParty
    customers: list[KnownParty]
    registered_names: set[str]
    professional_names: set[str]

    def dictionary(self, scenario: str) -> AccountDictionary:
        if scenario == "solo_profesional":
            return AccountDictionary((self.professional,))
        return AccountDictionary((self.professional, *self.customers))

    def registered(self, scenario: str) -> set[str]:
        if scenario == "solo_profesional":
            return self.professional_names
        return self.registered_names


def _strings(*values: object) -> tuple[str, ...]:
    return tuple(str(value) for value in values if value)


def _build_accounts(truths: list[Truth]) -> dict[str, Account]:
    accounts: dict[str, Account] = {}
    for slug in sorted({truth.professional for truth in truths}):
        own = [truth for truth in truths if truth.professional == slug]
        tax_id = Counter(t.issuer.get("tax_id") for t in own if t.issuer).most_common(1)[0][0]
        issued = [truth for truth in own if truth.issuer.get("tax_id") == tax_id]
        name = issued[0].issuer["name"]
        names = {name}
        contact: dict[str, set[str]] = {"email": set(), "telefono": set(), "iban": set()}
        customers: dict[str, KnownParty] = {}
        for truth in issued:
            known = {truth.issuer.get("name"), truth.customer.get("name")}
            for kind, value in truth.personal:
                if kind == "nombre" and value not in known:
                    names.add(value)  # nombre comercial del profesional
                elif kind in contact:
                    contact[kind].add(value)
            customer_name = truth.customer.get("name")
            if customer_name and customer_name not in customers:
                customers[customer_name] = KnownParty(
                    role=PartyRole.CUSTOMER,
                    names=(customer_name,),
                    tax_ids=_strings(truth.customer.get("tax_id")),
                    addresses=_strings(truth.customer.get("address")),
                )
        professional = KnownParty(
            role=PartyRole.PROFESSIONAL,
            names=tuple(sorted(names)),
            tax_ids=_strings(tax_id),
            addresses=_strings(issued[0].issuer.get("address")),
            emails=tuple(sorted(contact["email"])),
            phones=tuple(sorted(contact["telefono"])),
            ibans=tuple(sorted(contact["iban"])),
        )
        accounts[slug] = Account(
            professional=professional,
            customers=list(customers.values()),
            registered_names=names | set(customers),
            professional_names=names,
        )
    return accounts


@dataclass
class Tally:
    total: int = 0
    hits: int = 0
    absent: int = 0
    examples: list[str] = field(default_factory=list)

    def add(self, *, present: bool, hit: bool, example: str) -> None:
        if not present:
            self.absent += 1
            return
        self.total += 1
        if hit:
            self.hits += 1
            self.examples.append(example)

    def as_dict(self, *, detail: bool) -> dict[str, Any]:
        result: dict[str, Any] = {"total": self.total, "hits": self.hits, "absent": self.absent}
        if detail:
            result["examples"] = self.examples
        return result


@dataclass
class ScenarioResult:
    leaks: dict[str, Tally] = field(default_factory=lambda: {k: Tally() for k in IDENTIFIER_KINDS})
    registered_names: Tally = field(default_factory=Tally)
    # «hits»: no registrados que siguen visibles (no detectados).
    unregistered_missed: Tally = field(default_factory=Tally)
    unregistered_token_leaks: Tally = field(default_factory=Tally)
    addresses: Tally = field(default_factory=Tally)
    concepts_altered: Tally = field(default_factory=Tally)
    seconds: list[float] = field(default_factory=list)


def _evaluate(
    truth: Truth, text: str, output: str, registered: set[str], result: ScenarioResult
) -> None:
    for kind, value in truth.personal:
        present = _present(value, kind, text)
        leaked = present and _present(value, kind, output)
        example = f"{truth.doc_id} {kind}: {value}"
        if kind in IDENTIFIER_KINDS:
            result.leaks[kind].add(present=present, hit=leaked, example=example)
        elif kind == "direccion":
            result.addresses.add(present=present, hit=leaked, example=example)
        elif value in registered:
            result.registered_names.add(present=present, hit=leaked, example=example)
        else:
            result.unregistered_missed.add(present=present, hit=leaked, example=example)
            tokens = _remaining_tokens(value, output) if present else []
            result.unregistered_token_leaks.add(
                present=present, hit=bool(tokens), example=f"{example} -> {tokens}"
            )
    for concept in truth.concepts:
        present = _present(concept, "concepto", text)
        altered = present and not _present(concept, "concepto", output)
        result.concepts_altered.add(present=present, hit=altered, example=concept)


def _ratio(tally: Tally) -> str:
    if not tally.total:
        return "sin casos"
    return f"{tally.hits}/{tally.total} ({100 * tally.hits / tally.total:.2f} %)"


def _detected(tally: Tally) -> str:
    if not tally.total:
        return "sin casos"
    detected = tally.total - tally.hits
    return f"{detected}/{tally.total} ({100 * detected / tally.total:.2f} %)"


def _timing(seconds: list[float]) -> dict[str, float] | None:
    if not seconds:
        return None
    return {"media": round(statistics.fmean(seconds), 3), "max": round(max(seconds), 3)}


def _rss_mib() -> float | None:
    status = Path("/proc/self/status")
    if not status.exists():
        return None
    match = re.search(r"VmRSS:\s+(\d+) kB", status.read_text())
    return int(match.group(1)) / 1024 if match else None


@dataclass
class _Read:
    truth: Truth
    document: DocumentText | None
    seconds: float
    rejected: str | None = None


async def _read_all(truths: list[Truth], *, skip_ocr: bool, concurrency: int) -> list[_Read]:
    """Lee los PDF. Con ``concurrency`` > 1 los tiempos por documento no son comparables."""
    reader = ReadDocumentText(PdfPlumberReader(), TesseractOcr())
    semaphore = asyncio.Semaphore(concurrency)

    async def read(truth: Truth) -> _Read:
        async with semaphore:
            started = time.perf_counter()
            try:
                document = await reader(truth.pdf.read_bytes())
            except PdfRejectedError as error:
                return _Read(truth, None, 0.0, error.reason.value)
            return _Read(truth, document, time.perf_counter() - started)

    selected = [truth for truth in truths if not (skip_ocr and truth.scanned)]
    return list(await asyncio.gather(*(read(truth) for truth in selected)))


async def measure(*, skip_ocr: bool, detail: bool, concurrency: int = 1) -> dict[str, Any]:
    """Informe completo. Los ``_tallies`` de cada escenario son los recuentos sin resumir."""
    truths = _load_truths()
    accounts = _build_accounts(truths)
    texts: dict[str, DocumentText] = {}
    read_seconds: list[float] = []
    ocr_seconds: list[float] = []
    classification = Counter[str]()
    rejected: list[str] = []
    if skip_ocr:
        classification["omitido_sin_ocr"] = sum(truth.scanned for truth in truths)
    for read in await _read_all(truths, skip_ocr=skip_ocr, concurrency=concurrency):
        if read.document is None:
            rejected.append(f"{read.truth.doc_id}: {read.rejected}")
            continue
        texts[read.truth.doc_id] = read.document
        detected = read.document.ocr_pages > 0
        (ocr_seconds if detected else read_seconds).append(read.seconds)
        classification["ocr" if detected else "texto"] += 1
        if detected != read.truth.scanned:
            classification["discrepancias_con_manifiesto"] += 1

    rss_before = _rss_mib()
    pseudonymizer = PresidioPseudonymizer()
    started = time.perf_counter()
    pseudonymizer.load()
    load_seconds = time.perf_counter() - started
    rss_after = _rss_mib()

    scenarios: dict[str, Any] = {}
    for scenario in ("clientes_registrados", "solo_profesional"):
        result = ScenarioResult()
        for truth in truths:
            document = texts.get(truth.doc_id)
            if document is None:
                continue
            account = accounts[truth.professional]
            started = time.perf_counter()
            prompt = await pseudonymizer.pseudonymize(
                document.text, dictionary=account.dictionary(scenario), aliases=AliasTable()
            )
            result.seconds.append(time.perf_counter() - started)
            _evaluate(truth, document.text, prompt.text, account.registered(scenario), result)
        scenarios[scenario] = {
            "fugas": {k: v.as_dict(detail=detail) for k, v in result.leaks.items()},
            "fugas_nombres_registrados": result.registered_names.as_dict(detail=detail),
            "nombres_no_registrados_sin_detectar": result.unregistered_missed.as_dict(
                detail=detail
            ),
            "nombres_no_registrados_con_palabras_visibles": (
                result.unregistered_token_leaks.as_dict(detail=detail)
            ),
            "direcciones_visibles": result.addresses.as_dict(detail=detail),
            "conceptos_alterados": result.concepts_altered.as_dict(detail=detail),
            "segundos_por_documento": _timing(result.seconds),
            "_tallies": result,
        }
    return {
        "documentos": len(truths),
        "lectura": {
            "clasificacion": dict(classification),
            "rechazados": rejected,
            "segundos_por_documento": {
                "texto": _timing(read_seconds),
                "ocr": _timing(ocr_seconds),
                "todos": _timing(read_seconds + ocr_seconds),
            },
            "concurrencia": concurrency,
        },
        "seudonimizacion": {
            "carga_modelo_segundos": round(load_seconds, 2),
            "memoria_mib": {"antes": rss_before, "despues": rss_after},
            "escenarios": scenarios,
        },
    }


def _print_summary(report: dict[str, Any]) -> None:
    reading = report["lectura"]
    print(f"Documentos: {report['documentos']}")
    print(f"Lectura: {reading['clasificacion']}; rechazados: {len(reading['rechazados'])}")
    print(f"Segundos por documento: {reading['segundos_por_documento']}")
    privacy = report["seudonimizacion"]
    print(f"Carga de spaCy y Presidio: {privacy['carga_modelo_segundos']} s")
    print(f"Memoria (MiB): {privacy['memoria_mib']}")
    for name, scenario in privacy["escenarios"].items():
        tallies: ScenarioResult = scenario["_tallies"]
        print(f"\n== {name}")
        for kind, tally in tallies.leaks.items():
            print(f"  Fugas {kind}: {_ratio(tally)}; no aparecen en el texto: {tally.absent}")
        print(f"  Fugas de nombres registrados: {_ratio(tallies.registered_names)}")
        print(f"  Nombres no registrados detectados: {_detected(tallies.unregistered_missed)}")
        print(
            "  No registrados con alguna palabra visible: "
            f"{_ratio(tallies.unregistered_token_leaks)}"
        )
        print(f"  Direcciones visibles: {_ratio(tallies.addresses)}")
        print(f"  Conceptos de línea alterados: {_ratio(tallies.concepts_altered)}")
        print(f"  Segundos por documento: {scenario['segundos_por_documento']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", type=Path, help="escribe el informe completo en JSON")
    parser.add_argument("--sin-ocr", action="store_true", help="omite los escaneados")
    parser.add_argument("--detalle", action="store_true", help="cita los valores (sintéticos)")
    args = parser.parse_args(argv)
    report = asyncio.run(measure(skip_ocr=args.sin_ocr, detail=args.detalle))
    _print_summary(report)
    if args.detalle:
        for name, scenario in report["seudonimizacion"]["escenarios"].items():
            tallies: ScenarioResult = scenario["_tallies"]
            print(f"\n-- {name}: lo que queda visible")
            for line in _missed(tallies):
                print(f"  {line}")
    if args.json:
        for scenario in report["seudonimizacion"]["escenarios"].values():
            scenario.pop("_tallies")
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


def _missed(tallies: ScenarioResult) -> list[str]:
    leaked: list[str] = []
    for tally in (*tallies.leaks.values(), tallies.registered_names):
        leaked.extend(f"FUGA {example}" for example in tally.examples)
    leaked.extend(f"SIN DETECTAR {example}" for example in tallies.unregistered_missed.examples)
    leaked.extend(f"PALABRAS {example}" for example in tallies.unregistered_token_leaks.examples)
    return leaked


if __name__ == "__main__":
    sys.exit(main())
