"""Medición preliminar de la lectura de PDF y de la seudonimización (Bloque 4, RNF-05, RNF-17).

Uso, desde ``backend/`` (el OCR necesita Tesseract con el idioma ``spa``)::

    uv run python tools/measure_ingestion.py              # resumen
    uv run python tools/measure_ingestion.py --json out.json
    uv run python tools/measure_ingestion.py --detalle    # cita los valores que se escapan
    uv run python tools/measure_ingestion.py --lote reserva   # RNF-17 (docs/04 §4.2)
    uv run python tools/measure_ingestion.py --lote compras   # RNF-17 con proveedores (§4.8)

Con ``--lote reserva`` mide RNF-17 sobre el lote de reserva
(``samples/holdout/`` y ``evals/privacy/holdout/``: PDF, textos libres y
``accounts.json``) con la metodología de docs/04 §4.2; ver la sección «lote
de reserva» más abajo. Sin Tesseract, los escaneados no se pueden leer y se
informan como omitidos: las deformaciones del OCR solo se miden con él.

``--lote compras`` aplica la misma metodología a los documentos de proveedores
(``samples/purchases/`` y ``evals/purchases/``, Bloque 9b), con los proveedores
dados de alta en el diccionario de la cuenta.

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
import json
import re
import statistics
import sys
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from kapataz.application.interpretation.locations import date_forms, money_forms
from kapataz.application.interpretation.pages import pseudonymize_pages
from kapataz.application.interpretation.prompts import (
    classification_prompt,
    classification_task,
    extraction_prompt,
    extraction_task,
)
from kapataz.application.ports.pdf import DocumentText, OcrError, PdfRejectedError
from kapataz.application.ports.pseudonymizer import (
    AccountDictionary,
    AliasKind,
    AliasTable,
    KnownParty,
    PartyRole,
    SanitizedPrompt,
)
from kapataz.application.ports.structured_llm import render_document
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.billing.money import Money
from kapataz.domain.documents.extraction import DocumentKind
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
PURCHASES_DIR = REPO_ROOT / "evals" / "purchases"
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
        """En la primera importación, ni los clientes ni los proveedores están registrados."""
        if scenario == "primera_importacion" and self.holder in {"cliente", "proveedor"}:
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
    # Lo impreso (verdad de referencia) de un PDF: para medir lo que la
    # seudonimización tapa sin ser un dato personal.
    extraction: dict[str, Any] | None = None
    # La clase que da el clasificador: va en la tarea de la extracción.
    kind: DocumentKind = DocumentKind.INVOICE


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


def _pdf_items(directory: Path) -> list[HoldoutItem]:
    """Los documentos de un lote, desde su verdad de referencia."""
    items: list[HoldoutItem] = []
    for path in sorted(directory.glob("*/doc-*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        kind = DocumentKind(data["document_type"])
        items.append(
            HoldoutItem(
                item_id=str(data["id"]),
                professional=str(data["professional"]),
                channel="pdf",
                pdf=REPO_ROOT / data["pdf"],
                scanned=bool(data["scanned"]),
                text=None,
                personal=_personal(data["personal_data"]),
                extraction=data.get("extraction"),
                # Un «otro» no llega a la extracción: se mide como si fuera una factura.
                kind=DocumentKind.INVOICE if kind is DocumentKind.OTHER else kind,
            )
        )
    return items


def _load_holdout() -> list[HoldoutItem]:
    items = _pdf_items(HOLDOUT_DIR)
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
    """La cuenta de ``accounts.json``: el profesional, sus clientes y sus proveedores."""

    professional: KnownParty
    customers: tuple[KnownParty, ...]
    suppliers: tuple[KnownParty, ...] = ()

    def dictionary(self, scenario: str) -> AccountDictionary:
        if scenario == "primera_importacion":
            return AccountDictionary((self.professional,))
        return AccountDictionary((self.professional, *self.customers, *self.suppliers))


def _known_parties(raw: list[dict[str, Any]], role: PartyRole) -> tuple[KnownParty, ...]:
    return tuple(
        KnownParty(
            role=role,
            names=(str(party["name"]),),
            tax_ids=_strings(party.get("tax_id")),
            addresses=_strings(party.get("address")),
        )
        for party in raw
    )


def _lot_accounts(directory: Path) -> dict[str, HoldoutAccount]:
    data = json.loads((directory / "accounts.json").read_text(encoding="utf-8"))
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
        accounts[str(account["professional"])] = HoldoutAccount(
            professional,
            _known_parties(account["customers"], PartyRole.CUSTOMER),
            _known_parties(account.get("suppliers", []), PartyRole.SUPPLIER),
        )
    return accounts


def _tuning_accounts() -> dict[str, HoldoutAccount]:
    return {
        slug: HoldoutAccount(account.professional, tuple(account.customers))
        for slug, account in _build_accounts(_load_truths()).items()
    }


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
    # Falsos positivos: «hits», seudónimos cuyo valor no es un dato personal del documento.
    false_aliases: Count = field(default_factory=Count)
    # Número, fecha, base y total impresos que estaban en el texto y ya no están.
    critical_altered: Count = field(default_factory=Count)
    # Conceptos de línea con alguna palabra tapada que no es de un dato personal.
    concepts_altered: Count = field(default_factory=Count)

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


async def _pdf_payloads(
    document: DocumentText,
    kind: DocumentKind,
    dictionary: AccountDictionary,
    pseudonymizer: PresidioPseudonymizer,
) -> tuple[list[str], int, AliasTable, str]:
    """Lo que el intérprete enviaría en sus dos peticiones, con la misma preparación de páginas.

    Devuelve los payloads, las páginas que no son ``SanitizedPrompt``, la tabla
    de equivalencias y el documento delimitado (sin el prompt de sistema).
    """
    aliases = AliasTable()
    pages = await pseudonymize_pages(
        pseudonymizer, document, dictionary=dictionary, aliases=aliases
    )
    not_sanitized = sum(type(page.text) is not SanitizedPrompt for page in pages)
    rendered = render_document(pages)
    payloads = [
        "\n".join((classification_prompt().system.text, rendered, classification_task().text)),
        "\n".join(
            (
                extraction_prompt().system.text,
                rendered,
                extraction_task(kind).text,
            )
        ),
    ]
    return payloads, not_sanitized, aliases, rendered


_IDENTIFIER_ALIASES = frozenset(
    {AliasKind.TAX_ID, AliasKind.EMAIL, AliasKind.PHONE, AliasKind.IBAN}
)
_MIN_IDENTIFIER_OVERLAP = 4


def _personal_values(item: HoldoutItem) -> list[str]:
    values = [datum.value for datum in item.personal]
    extraction = item.extraction or {}
    for party in ("issuer", "customer"):
        printed = extraction.get(party) or {}
        values.extend(
            str(printed[key]) for key in ("name", "tax_id", "address") if printed.get(key)
        )
    return values


def alias_is_personal(kind: AliasKind, value: str, personal: list[str]) -> bool:
    """Si el valor sustituido es (sobre todo) un dato personal del documento.

    Identificadores: el mismo, o casi (errores de OCR), que uno del documento.
    Textos: la mitad o más de sus palabras de tres letras o más están en
    algún dato personal del documento («Callejón ... Torrelavega Factura»
    es un domicilio con una palabra de más, no un falso positivo).
    """
    if kind in _IDENTIFIER_ALIASES:
        target = _alnum(value)
        if len(target) < _MIN_IDENTIFIER_OVERLAP:
            return False
        for other in personal:
            compact = _alnum(other)
            if len(compact) < _MIN_IDENTIFIER_OVERLAP:
                continue
            if target in compact or compact in target:
                return True
            if fuzzy_find(compact, target, _max_errors(compact)) is not None:
                return True
        return False
    words = list(re.findall(r"[^\W_]{3,}", _norm(value)))
    if not words:
        return False
    personal_words = {
        word for other in personal for word in re.findall(r"[^\W_]{3,}", _norm(other))
    }
    return sum(word in personal_words for word in words) * 2 >= len(words)


def _printed_forms(extraction: dict[str, Any]) -> list[tuple[str, set[str]]]:
    forms: list[tuple[str, set[str]]] = []
    if extraction.get("number"):
        forms.append(("numero", {str(extraction["number"])}))
    if extraction.get("date"):
        forms.append(("fecha", date_forms(date.fromisoformat(str(extraction["date"])))))
    if extraction.get("total") is not None:
        forms.append(("total", money_forms(Money(Decimal(str(extraction["total"]))))))
    forms.extend(
        ("base", money_forms(Money(Decimal(str(row["base"])))))
        for row in extraction.get("vat_breakdown") or []
        if row.get("base") is not None
    )
    return forms


def _tokens_of(text: str) -> set[str]:
    return {token.strip(".,;:()€") for token in _norm(text).split()}


_CONCEPT_WORD = re.compile(r"[^\W\d_]{4,}")


def concept_words(concept: str, personal: list[str]) -> list[str]:
    """Las palabras de un concepto que no deben taparse: las que no son de un dato personal.

    Se quitan las palabras de cada dato personal del documento que aparece
    entero en el concepto («... en el local de Elisa Ochoa Hierro»): taparlas es
    la sustitución correcta, y si se escapan lo cuentan las fugas. Una palabra
    que solo coincide con parte de un dato («tubo de hierro» con un cliente
    apellidado Hierro) sigue contando.
    """
    plain = _norm(concept)
    personal_words: set[str] = set()
    for value in personal:
        target = _norm(value)
        if target and re.search(rf"(?<![^\W_]){re.escape(target)}(?![^\W_])", plain):
            personal_words.update(_CONCEPT_WORD.findall(target))
    return [word for word in _CONCEPT_WORD.findall(plain) if word not in personal_words]


def _score_content(item: HoldoutItem, text: str, output: str, result: HoldoutResult) -> None:
    """Lo que no es un dato personal y no debe taparse: campos críticos y conceptos."""
    extraction = item.extraction or {}
    personal = _personal_values(item)
    before, after = _tokens_of(text), _tokens_of(output)
    for name, forms in _printed_forms(extraction):
        plain = {_norm(form) for form in forms}
        if not plain & before:
            continue
        result.critical_altered.add(hit=not plain & after, example=f"{item.item_id} {name}")
    for line in extraction.get("lines") or []:
        concept = str(line.get("concept") or "")
        visible = [word for word in concept_words(concept, personal) if word in before]
        if not visible:
            continue
        lost = [word for word in visible if word not in after]
        result.concepts_altered.add(hit=bool(lost), example=f"{item.item_id} {concept} -> {lost}")


def _score_aliases(item: HoldoutItem, aliases: AliasTable, result: HoldoutResult) -> None:
    personal = _personal_values(item)
    for alias in aliases:
        result.false_aliases.add(
            hit=not alias_is_personal(alias.kind, alias.value, personal),
            example=f"{item.item_id} {alias.kind.value}: {alias.value}",
        )


async def measure_holdout(*, skip_ocr: bool, detail: bool) -> dict[str, Any]:
    """RNF-17 sobre el lote de reserva, con los dos escenarios de diccionario."""
    return await _measure_lot(
        "reserva",
        _load_holdout(),
        _lot_accounts(HOLDOUT_DIR),
        HOLDOUT_DIR / "manifest.json",
        skip_ocr=skip_ocr,
        detail=detail,
    )


async def measure_tuning_rnf17(*, skip_ocr: bool, detail: bool) -> dict[str, Any]:
    """La misma metodología sobre el lote de ajuste: aquí sí se ajusta."""
    return await _measure_lot(
        "ajuste",
        _pdf_items(TRUTH_DIR),
        _tuning_accounts(),
        TRUTH_DIR / "manifest.json",
        skip_ocr=skip_ocr,
        detail=detail,
    )


async def measure_purchases_rnf17(*, skip_ocr: bool, detail: bool) -> dict[str, Any]:
    """RNF-17 ampliado a los proveedores, sobre el lote de compras (docs/04 §4.8)."""
    return await _measure_lot(
        "compras",
        _pdf_items(PURCHASES_DIR),
        _lot_accounts(PURCHASES_DIR),
        PURCHASES_DIR / "manifest.json",
        skip_ocr=skip_ocr,
        detail=detail,
    )


async def _measure_lot(
    lot: str,
    items: list[HoldoutItem],
    accounts: dict[str, HoldoutAccount],
    manifest_path: Path,
    *,
    skip_ocr: bool,
    detail: bool,
) -> dict[str, Any]:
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
                aliases = AliasTable()
                prompt = await pseudonymizer.pseudonymize(
                    item.text, dictionary=dictionary, aliases=aliases
                )
                payloads = [prompt.text]
                result.not_sanitized += type(prompt) is not SanitizedPrompt
            elif item.item_id in documents:
                document = documents[item.item_id]
                payloads, wrong, aliases, rendered = await _pdf_payloads(
                    document, item.kind, dictionary, pseudonymizer
                )
                result.not_sanitized += wrong
                _score_content(item, document.text, rendered, result)
            else:
                continue
            result.payloads += len(payloads)
            result.non_textual += non_textual(payloads)
            _score(item, "\n".join(payloads), scenario, result)
            _score_aliases(item, aliases, result)
        scenarios[scenario] = _holdout_report(result, detail=detail)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))  # noqa: ASYNC240
    return {
        "lote": lot,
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
        "seudonimos_sin_dato_personal": result.false_aliases.as_dict(detail=detail),
        "campos_criticos_tapados": result.critical_altered.as_dict(detail=detail),
        "conceptos_tapados": result.concepts_altered.as_dict(detail=detail),
        "payloads": result.payloads,
        "payloads_no_textuales": result.non_textual,
        "paginas_sin_seudonimizar": result.not_sanitized,
        "documentos_sin_payload": result.failed,
    }


def _print_holdout(report: dict[str, Any]) -> None:
    print(f"Lote {report['lote']} (dataset {report['dataset_sha256'][:12]})")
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
        for key, label in (
            ("seudonimos_sin_dato_personal", "Seudónimos sin dato personal (falsos positivos)"),
            ("campos_criticos_tapados", "Campos críticos tapados (número, fecha, base, total)"),
            ("conceptos_tapados", "Conceptos con alguna palabra tapada (sin datos personales)"),
        ):
            count = scenario[key]
            print(f"  {label}: {count['hits']}/{count['total']}")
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
        for key, label in (
            ("seudonimos_sin_dato_personal", "FALSO POSITIVO"),
            ("campos_criticos_tapados", "CAMPO TAPADO"),
            ("conceptos_tapados", "CONCEPTO TAPADO"),
        ):
            for example in scenario[key].get("examples", []):
                print(f"  {label} {example}")


_RNF17_LOTS = {
    "ajuste-rnf17": measure_tuning_rnf17,
    "reserva": measure_holdout,
    "compras": measure_purchases_rnf17,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", type=Path, help="escribe el informe completo en JSON")
    parser.add_argument("--sin-ocr", action="store_true", help="omite los escaneados")
    parser.add_argument("--detalle", action="store_true", help="cita los valores (sintéticos)")
    parser.add_argument(
        "--lote",
        choices=("ajuste", *_RNF17_LOTS),
        default="ajuste",
        help=(
            "ajuste: samples/ (por defecto); ajuste-rnf17: samples/ con la metodología de "
            "RNF-17; reserva: RNF-17 sobre samples/holdout/; compras: RNF-17 con los "
            "proveedores sobre samples/purchases/"
        ),
    )
    args = parser.parse_args(argv)
    if args.lote in _RNF17_LOTS:
        measure_lot = _RNF17_LOTS[args.lote]
        holdout = asyncio.run(measure_lot(skip_ocr=args.sin_ocr, detail=args.detalle))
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
