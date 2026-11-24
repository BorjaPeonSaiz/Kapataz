"""Medición preliminar de la lectura de PDF y de la seudonimización (Bloque 4, RNF-05, RNF-17).

Uso, desde ``backend/`` (el OCR necesita Tesseract con el idioma ``spa``)::

    uv run python tools/measure_ingestion.py              # resumen
    uv run python tools/measure_ingestion.py --json out.json
    uv run python tools/measure_ingestion.py --detalle    # cita los valores que se escapan
    uv run python tools/measure_ingestion.py --lote reserva   # RNF-17 (docs/04 §4.2)

Con ``--lote reserva`` mide RNF-17 sobre el lote de reserva
(``samples/holdout/`` y ``evals/privacy/holdout/``: PDF, textos libres y
``accounts.json``) con la metodología de docs/04 §4.2; ver la sección «lote
de reserva» más abajo. Sin Tesseract, los escaneados no se pueden leer y se
informan como omitidos: las deformaciones del OCR solo se miden con él.

Sin ``--lote``, el lote de ajuste: lee los 156 PDF de ``samples/`` con
``PdfPlumberReader`` y ``TesseractOcr``,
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
import contextlib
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
from uuid import uuid4

from pydantic import BaseModel

from kapataz.application.interpretation.interpreter import LlmDocumentInterpreter
from kapataz.application.interpretation.schemas import ClassificationOutput
from kapataz.application.ports.ingestion import InterpretationFailedError
from kapataz.application.ports.llm import LlmUnavailableError
from kapataz.application.ports.pdf import OcrError, PdfRejectedError
from kapataz.application.ports.pseudonymizer import (
    AccountDictionary,
    AliasTable,
    KnownParty,
    PartyRole,
    SanitizedPrompt,
)
from kapataz.application.ports.structured_llm import LlmRoute, StructuredRequest
from kapataz.application.use_cases.read_document_text import DocumentText, ReadDocumentText
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.content_hash import ContentHash
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import SourceDocument
from kapataz.domain.documents.source_document import TextSource as DomainTextSource
from kapataz.infrastructure.clock import SystemClock
from kapataz.infrastructure.llm.fake_structured import FakeStructuredLlm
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


# ====================================================================== lote de reserva (RNF-17)
#
# Metodología de docs/04-evaluacion-ia.md §4.2 (Borja, 24/11/2026). Se mide lo
# que sale hacia el modelo: para los PDF, por el intérprete real (reglas
# locales, seudonimización por páginas con una tabla por documento y
# documento delimitado) con ``FakeStructuredLlm``, que guarda el texto exacto
# que enviaría el adaptador; para los textos libres, el ``SanitizedPrompt``
# que daría el seudonimizador. Nada llega a la API de Claude.
#
# - Fugas de datos registrados: NIF, emails, teléfonos, IBAN y nombres del
#   profesional y de los clientes registrados que aparecen en algún payload.
#   Un identificador que el OCR deforma y llega reconocible cuenta como fuga:
#   se busca sobre el texto compacto (solo letras y cifras), con O, I y L
#   plegadas a 0 y 1, y con 1 error de edición (hasta 12 caracteres) o 2 (más
#   largos); un email, también por su parte local (6 caracteres o más).
# - Detección de nombres no registrados, por ocurrencia: un nombre está fugado
#   si aparece completo o si aparece alguno de sus componentes que no sea
#   palabra común (``common_words``).
# - Payloads no textuales: páginas que no son ``SanitizedPrompt`` o texto con
#   la firma de un PDF, una imagen o un audio, o un bloque largo en base64.
#
# NO se ajustan reglas mirando estos fallos: si se ajustan, el lote se
# regenera con otra semilla (``gen_synthetic.py --holdout-seed``).

HOLDOUT_DIR = REPO_ROOT / "evals" / "privacy" / "holdout"
HOLDOUT_SCENARIOS = ("cuenta_de_evaluacion", "primera_importacion")
REGISTERED_KINDS = ("nif", "email", "telefono", "iban", "nombre")
RNF17_MIN_DETECTION = 0.98
# Partículas de un nombre que no son nombre ni apellido.
_PARTICLES = frozenset({"de", "del", "la", "las", "los", "y", "e", "i", "da", "do", "dos", "das"})
_MIN_COMPONENT_CHARS = 3
# Hasta 12 caracteres (NIF, teléfono) se tolera un error de OCR; más largos, dos.
_SHORT_IDENTIFIER = 12
_MIN_EMAIL_LOCAL = 6
# Confusiones típicas del OCR que no impiden reconocer un identificador: se
# pliegan en los dos lados antes de contar errores.
_OCR_CONFUSIONS = str.maketrans({"O": "0", "I": "1", "L": "1"})
# Firmas de contenido no textual (RN-11): PDF, PNG, JPEG, GIF, TIFF, RIFF (WAV, WebP), Ogg, ID3.
_BINARY_MARKERS = (
    "%PDF",
    "\x89PNG",
    "\xff\xd8\xff",
    "JFIF",
    "GIF8",
    "II*\x00",
    "RIFF",
    "OggS",
    "ID3\x03",
)
_BASE64_RUN = re.compile(r"[A-Za-z0-9+/]{200,}={0,2}")


@dataclass(frozen=True)
class PersonalDatum:
    kind: str
    value: str
    holder: str
    registered: bool
    common_words: tuple[str, ...]

    def is_registered(self, scenario: str) -> bool:
        """En la primera importación, los datos de los clientes no están registrados."""
        if scenario == "primera_importacion" and self.holder == "cliente":
            return False
        return self.registered


@dataclass(frozen=True)
class HoldoutItem:
    item_id: str
    professional: str
    channel: str  # «pdf», «nota» o «dictado»
    pdf: Path | None
    scanned: bool
    text: str | None
    personal: tuple[PersonalDatum, ...]


def _personal(raw: list[dict[str, Any]]) -> tuple[PersonalDatum, ...]:
    return tuple(
        PersonalDatum(
            kind=str(item["kind"]),
            value=str(item["value"]),
            holder=str(item["holder"]),
            registered=bool(item["registered"]),
            common_words=tuple(str(word) for word in item.get("common_words", [])),
        )
        for item in raw
    )


def _load_holdout() -> list[HoldoutItem]:
    items: list[HoldoutItem] = []
    for path in sorted(HOLDOUT_DIR.glob("*/doc-*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        items.append(
            HoldoutItem(
                item_id=str(data["id"]),
                professional=str(data["professional"]),
                channel="pdf",
                pdf=REPO_ROOT / data["pdf"],
                scanned=bool(data["scanned"]),
                text=None,
                personal=_personal(data["personal_data"]),
            )
        )
    for path in sorted((HOLDOUT_DIR / "texts").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        items.extend(
            HoldoutItem(
                item_id=str(case["id"]),
                professional=str(data["professional"]),
                channel=str(case["channel"]),
                pdf=None,
                scanned=False,
                text=str(case["text"]),
                personal=_personal(case["personal_data"]),
            )
            for case in data["cases"]
        )
    return items


@dataclass(frozen=True)
class HoldoutAccount:
    """La cuenta de evaluación de ``accounts.json``: el profesional y todos sus clientes."""

    professional: KnownParty
    customers: tuple[KnownParty, ...]

    def dictionary(self, scenario: str) -> AccountDictionary:
        if scenario == "primera_importacion":
            return AccountDictionary((self.professional,))
        return AccountDictionary((self.professional, *self.customers))


def _holdout_accounts() -> dict[str, HoldoutAccount]:
    data = json.loads((HOLDOUT_DIR / "accounts.json").read_text(encoding="utf-8"))
    accounts: dict[str, HoldoutAccount] = {}
    for account in data["accounts"]:
        owner = account["owner"]
        professional = KnownParty(
            role=PartyRole.PROFESSIONAL,
            names=tuple(str(name) for name in owner["names"]),
            tax_ids=_strings(owner.get("tax_id")),
            addresses=_strings(owner.get("address")),
            emails=_strings(owner.get("email")),
            phones=_strings(owner.get("phone")),
            ibans=_strings(owner.get("iban")),
        )
        customers = tuple(
            KnownParty(
                role=PartyRole.CUSTOMER,
                names=(str(customer["name"]),),
                tax_ids=_strings(customer.get("tax_id")),
                addresses=_strings(customer.get("address")),
            )
            for customer in account["customers"]
        )
        accounts[str(account["professional"])] = HoldoutAccount(professional, customers)
    return accounts


# ---------------------------------------------------------------------- búsqueda en lo enviado


def _alnum(text: str) -> str:
    """Solo letras y cifras, sin tildes y en mayúsculas: «B-39.190.285» → «B39190285»."""
    return "".join(char for char in _norm(text) if char.isalnum()).upper()


def _max_errors(target: str) -> int:
    return 1 if len(target) <= _SHORT_IDENTIFIER else 2


def fuzzy_find(target: str, text: str, max_errors: int) -> int | None:
    """Menor distancia de edición de ``target`` a una subcadena de ``text`` (Sellers), o None."""
    if not target:
        return None
    previous = [0] * (len(text) + 1)
    for row, char in enumerate(target, start=1):
        current = [row] + [0] * len(text)
        for column, other in enumerate(text, start=1):
            current[column] = min(
                previous[column] + 1,
                current[column - 1] + 1,
                previous[column - 1] + (char != other),
            )
        previous = current
    best = min(previous)
    return best if best <= max_errors else None


def identifier_match(kind: str, value: str, payload: str) -> str | None:
    """«exacta», «deformada» (reconocible con errores de OCR) o None si no aparece."""
    compact_payload = _alnum(payload)
    target = _alnum(value)
    if target and target in compact_payload:
        return "exacta"
    if kind == "email":
        local = _norm(value.split("@", 1)[0])
        if len(local) >= _MIN_EMAIL_LOCAL and re.search(
            rf"(?<![a-z0-9]){re.escape(local)}", _norm(payload)
        ):
            return "deformada"
    folded = target.translate(_OCR_CONFUSIONS)
    distance = fuzzy_find(folded, compact_payload.translate(_OCR_CONFUSIONS), _max_errors(target))
    if distance is not None:
        return "deformada"
    return None


def name_components(datum: PersonalDatum) -> list[str]:
    common = {_norm(word) for word in datum.common_words}
    return [
        word
        for word in re.findall(r"[^\W\d_]+", _norm(datum.value))
        if len(word) >= _MIN_COMPONENT_CHARS and word not in _PARTICLES and word not in common
    ]


def name_leak(datum: PersonalDatum, payload: str) -> tuple[bool, list[str]]:
    """(completo, componentes visibles) del nombre en lo enviado."""
    normalized = _norm(payload)
    complete = _norm(datum.value) in normalized
    visible = [
        word
        for word in name_components(datum)
        if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", normalized)
    ]
    return complete, visible


def non_textual(texts: list[str]) -> int:
    """Payloads con firma de un fichero binario o con un bloque largo en base64."""
    return sum(
        any(marker in text for marker in _BINARY_MARKERS)
        or "\x00" in text
        or _BASE64_RUN.search(text) is not None
        for text in texts
    )


# ---------------------------------------------------------------------- recuentos


@dataclass
class Count:
    total: int = 0
    hits: int = 0
    examples: list[str] = field(default_factory=list)

    def add(self, *, hit: bool, example: str) -> None:
        self.total += 1
        if hit:
            self.hits += 1
            self.examples.append(example)

    def as_dict(self, *, detail: bool) -> dict[str, Any]:
        result: dict[str, Any] = {"total": self.total, "hits": self.hits}
        if detail:
            result["examples"] = self.examples
        return result


@dataclass
class HoldoutResult:
    registered_leaks: dict[str, Count] = field(
        default_factory=lambda: {kind: Count() for kind in REGISTERED_KINDS}
    )
    # De las fugas de identificadores, las que solo se reconocen con errores (OCR).
    deformed: Count = field(default_factory=Count)
    # «hits»: nombres no registrados fugados (completos o con algún componente).
    unregistered_by_channel: dict[str, Count] = field(default_factory=dict)
    unregistered_complete: Count = field(default_factory=Count)
    unregistered_identifiers: Count = field(default_factory=Count)
    addresses: dict[str, Count] = field(
        default_factory=lambda: {"registradas": Count(), "no_registradas": Count()}
    )
    payloads: int = 0
    non_textual: int = 0
    not_sanitized: int = 0
    failed: list[str] = field(default_factory=list)

    @property
    def unregistered(self) -> Count:
        merged = Count()
        for count in self.unregistered_by_channel.values():
            merged.total += count.total
            merged.hits += count.hits
            merged.examples.extend(count.examples)
        return merged

    def registered_total(self) -> int:
        return sum(count.hits for count in self.registered_leaks.values())

    def passes(self) -> bool:
        unregistered = self.unregistered
        detection = 1 - unregistered.hits / unregistered.total if unregistered.total else 0.0
        return (
            self.registered_total() == 0
            and detection >= RNF17_MIN_DETECTION
            and self.non_textual == 0
            and self.not_sanitized == 0
            and not self.failed
        )


def _score(item: HoldoutItem, payload: str, scenario: str, result: HoldoutResult) -> None:
    for datum in item.personal:
        example = f"{item.item_id} {datum.holder} {datum.kind}: {datum.value}"
        registered = datum.is_registered(scenario)
        if datum.kind == "direccion":
            visible = _norm(datum.value) in _norm(payload)
            bucket = "registradas" if registered else "no_registradas"
            result.addresses[bucket].add(hit=visible, example=example)
        elif datum.kind == "nombre":
            complete, visible_words = name_leak(datum, payload)
            leaked = complete or bool(visible_words)
            detail = f"{example} -> {'completo' if complete else visible_words}"
            if registered:
                result.registered_leaks["nombre"].add(hit=leaked, example=detail)
            else:
                channel = "pdf" if item.channel == "pdf" else "textos"
                result.unregistered_by_channel.setdefault(channel, Count()).add(
                    hit=leaked, example=detail
                )
                result.unregistered_complete.add(hit=complete, example=example)
        elif datum.kind in IDENTIFIER_KINDS:
            match = identifier_match(datum.kind, datum.value, payload)
            if registered:
                result.registered_leaks[datum.kind].add(
                    hit=match is not None, example=f"{example} ({match})"
                )
                if match == "deformada":
                    result.deformed.add(hit=True, example=example)
            else:
                result.unregistered_identifiers.add(
                    hit=match is not None, example=f"{example} ({match})"
                )


def _classify_then_stop(request: StructuredRequest[BaseModel]) -> BaseModel | Exception:
    """Clasifica como factura y no extrae: basta para capturar las dos peticiones."""
    if request.route is LlmRoute.CLASSIFICATION:
        return ClassificationOutput.model_validate(
            {"clase": "factura", "tipo_de_otro": "no_aplica", "paginas_con_instrucciones": []}
        )
    return LlmUnavailableError("medición: no se extrae")


class _Dictionary:
    def __init__(self, value: AccountDictionary) -> None:
        self._value = value

    async def for_tenant(self, tenant_id: TenantId) -> AccountDictionary:  # noqa: ARG002
        return self._value


async def _pdf_payloads(
    document: DocumentText, dictionary: AccountDictionary, pseudonymizer: PresidioPseudonymizer
) -> tuple[list[str], int]:
    llm = FakeStructuredLlm(responder=_classify_then_stop)
    interpreter = LlmDocumentInterpreter(pseudonymizer, llm, _Dictionary(dictionary), SystemClock())
    uploaded = SourceDocument.upload(
        id=SourceDocumentId(uuid4()),
        tenant_id=TenantId(uuid4()),
        filename="reserva.pdf",
        content_hash=ContentHash.of(document.text.encode("utf-8")),
        at=SystemClock().now(),
    ).mark_read(DomainTextSource.OCR if document.ocr_pages else DomainTextSource.PDF_TEXT)
    with contextlib.suppress(InterpretationFailedError):
        await interpreter.interpret(uploaded, document)
    not_sanitized = sum(
        type(page.text) is not SanitizedPrompt
        for request in llm.requests
        for page in request.document
    )
    return [sent.text for sent in llm.sent], not_sanitized


async def measure_holdout(*, skip_ocr: bool, detail: bool) -> dict[str, Any]:
    """RNF-17 sobre el lote de reserva, con los dos escenarios de diccionario."""
    items = _load_holdout()
    accounts = _holdout_accounts()
    reader = ReadDocumentText(PdfPlumberReader(), TesseractOcr())
    documents: dict[str, DocumentText] = {}
    skipped: list[str] = []
    for item in items:
        if item.pdf is None:
            continue
        if skip_ocr and item.scanned:
            skipped.append(item.item_id)
            continue
        try:
            documents[item.item_id] = await reader(item.pdf.read_bytes())
        except (PdfRejectedError, OcrError) as error:
            skipped.append(f"{item.item_id}: {type(error).__name__}")
    pseudonymizer = PresidioPseudonymizer()
    pseudonymizer.load()
    scenarios: dict[str, Any] = {}
    for scenario in HOLDOUT_SCENARIOS:
        result = HoldoutResult()
        for item in items:
            dictionary = accounts[item.professional].dictionary(scenario)
            if item.text is not None:
                prompt = await pseudonymizer.pseudonymize(
                    item.text, dictionary=dictionary, aliases=AliasTable()
                )
                payloads = [prompt.text]
            elif item.item_id in documents:
                payloads, wrong = await _pdf_payloads(
                    documents[item.item_id], dictionary, pseudonymizer
                )
                result.not_sanitized += wrong
                if not payloads:
                    result.failed.append(item.item_id)
                    continue
            else:
                continue
            result.payloads += len(payloads)
            result.non_textual += non_textual(payloads)
            _score(item, "\n".join(payloads), scenario, result)
        scenarios[scenario] = _holdout_report(result, detail=detail)
    manifest = json.loads((HOLDOUT_DIR / "manifest.json").read_text(encoding="utf-8"))
    return {
        "lote": "reserva",
        "dataset_sha256": manifest["dataset_sha256"],
        "pdf_leidos": len(documents),
        "pdf_omitidos": skipped,
        "ocr_paginas": sum(document.ocr_pages for document in documents.values()),
        "textos": sum(item.text is not None for item in items),
        "escenarios": scenarios,
    }


def _holdout_report(result: HoldoutResult, *, detail: bool) -> dict[str, Any]:
    unregistered = result.unregistered
    detected = unregistered.total - unregistered.hits
    return {
        "cumple_rnf17": result.passes(),
        "fugas_registrados": {
            kind: count.as_dict(detail=detail) for kind, count in result.registered_leaks.items()
        },
        "fugas_registrados_total": result.registered_total(),
        "fugas_deformadas_por_ocr": result.deformed.as_dict(detail=detail),
        "nombres_no_registrados": {
            "detectados": detected,
            "total": unregistered.total,
            "deteccion": round(detected / unregistered.total, 4) if unregistered.total else None,
            "por_canal": {
                channel: count.as_dict(detail=detail)
                for channel, count in sorted(result.unregistered_by_channel.items())
            },
            "fugados_completos": result.unregistered_complete.as_dict(detail=detail),
        },
        "identificadores_no_registrados_visibles": result.unregistered_identifiers.as_dict(
            detail=detail
        ),
        "direcciones_visibles": {
            bucket: count.as_dict(detail=detail) for bucket, count in result.addresses.items()
        },
        "payloads": result.payloads,
        "payloads_no_textuales": result.non_textual,
        "paginas_sin_seudonimizar": result.not_sanitized,
        "documentos_sin_payload": result.failed,
    }


def _print_holdout(report: dict[str, Any]) -> None:
    print(f"Lote de reserva (dataset {report['dataset_sha256'][:12]})")
    print(
        f"PDF leídos: {report['pdf_leidos']} (páginas con OCR: {report['ocr_paginas']}); "
        f"omitidos: {report['pdf_omitidos']}; textos: {report['textos']}"
    )
    for name, scenario in report["escenarios"].items():
        print(f"\n== {name}: cumple RNF-17: {scenario['cumple_rnf17']}")
        for kind, count in scenario["fugas_registrados"].items():
            print(f"  Fugas de {kind} registrados: {count['hits']}/{count['total']}")
        print(f"  De ellas, deformadas por el OCR: {scenario['fugas_deformadas_por_ocr']['hits']}")
        names = scenario["nombres_no_registrados"]
        print(
            f"  Nombres no registrados detectados: {names['detectados']}/{names['total']}"
            f" ({names['deteccion']})"
        )
        for channel, count in names["por_canal"].items():
            print(f"    {channel}: fugados {count['hits']}/{count['total']}")
        print(f"    fugados completos: {names['fugados_completos']['hits']}")
        visible = scenario["identificadores_no_registrados_visibles"]
        print(f"  Identificadores no registrados visibles: {visible['hits']}/{visible['total']}")
        for bucket, count in scenario["direcciones_visibles"].items():
            print(f"  Direcciones {bucket} visibles: {count['hits']}/{count['total']}")
        print(
            f"  Payloads: {scenario['payloads']}; no textuales: "
            f"{scenario['payloads_no_textuales']}; páginas sin seudonimizar: "
            f"{scenario['paginas_sin_seudonimizar']}; sin payload: "
            f"{scenario['documentos_sin_payload']}"
        )


def _print_holdout_detail(report: dict[str, Any]) -> None:
    for name, scenario in report["escenarios"].items():
        print(f"\n-- {name}: fallos")
        for kind, count in scenario["fugas_registrados"].items():
            for example in count.get("examples", []):
                print(f"  FUGA {kind} {example}")
        for count in scenario["nombres_no_registrados"]["por_canal"].values():
            for example in count.get("examples", []):
                print(f"  NO DETECTADO {example}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", type=Path, help="escribe el informe completo en JSON")
    parser.add_argument("--sin-ocr", action="store_true", help="omite los escaneados")
    parser.add_argument("--detalle", action="store_true", help="cita los valores (sintéticos)")
    parser.add_argument(
        "--lote",
        choices=("ajuste", "reserva"),
        default="ajuste",
        help="ajuste: samples/ (por defecto); reserva: RNF-17 sobre samples/holdout/",
    )
    args = parser.parse_args(argv)
    if args.lote == "reserva":
        holdout = asyncio.run(measure_holdout(skip_ocr=args.sin_ocr, detail=args.detalle))
        _print_holdout(holdout)
        if args.detalle:
            _print_holdout_detail(holdout)
        if args.json:
            args.json.write_text(
                json.dumps(holdout, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        return 0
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
