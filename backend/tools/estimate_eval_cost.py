"""Estimación del coste de la evaluación 4.1 sin llamar a Claude (docs/04 §3.7, §4.1 y §4.5).

Uso, desde ``backend/`` (el OCR necesita Tesseract con el idioma ``spa``)::

    uv run python tools/estimate_eval_cost.py                 # resumen
    uv run python tools/estimate_eval_cost.py --json out.json # con el detalle por documento
    uv run python tools/estimate_eval_cost.py --skip-ocr      # sin Tesseract: omite los escaneados

Pasa los 156 PDF de ``samples/`` por el camino real de la ingesta (lectura con
``PdfPlumberReader`` y ``TesseractOcr``, seudonimización con
``PresidioPseudonymizer`` y la cuenta en su primera importación, construcción
de las peticiones por ``LlmDocumentInterpreter``) con ``FakeStructuredLlm``,
que responde lo que dice la verdad de referencia. Así se capturan las
peticiones exactas de clasificación y extracción, sin clave ni coste.

**Tokens.** No hay clave para ``count_tokens``: se estiman con caracteres por
token, con los espacios repetidos contados una vez. Dos escenarios:

- *central*: 2,3 caracteres por token en los prompts (prosa en español) y 2,0
  en el documento, el esquema y la salida JSON (cifras, puntuación, etiquetas
  de seudónimo y restos de maquetación u OCR). Parte de unos 3 caracteres por
  token en español con el tokenizador anterior y del +30 % de tokens del
  tokenizador de los modelos 4.7 y posteriores (página de precios oficial).
- *pesimista*: 1,7 caracteres por token en todo.

El esquema de ``output_config.format`` se cuenta como entrada, junto con el
prompt que la API inyecta para la salida estructurada (``FORMAT_OVERHEAD``):
la documentación dice que cuesta tokens, pero no cuántos. En el escenario
central va en el prefijo en caché (cambiar el formato invalida la caché, así
que forma parte del prefijo); en el pesimista, no.

**Salida.** El JSON que devolvería el modelo, construido desde la verdad de
referencia con el esquema real, más el pensamiento adaptativo, que no se puede
apagar en ``claude-opus-5-5`` y se cobra como salida. La documentación no da
cifras por nivel de ``effort``: ``THINKING`` son supuestos explícitos, central
y pesimista, por ruta y nivel. La primera ejecución de pago los sustituye por
el uso real (``usage`` de la API, que guarda ``RecordingLlm``).

**Precios.** ``PRICES``: los de la página oficial del día, con fecha y fuente.
El arnés de pago los usa para el coste real. Si cambian, se actualiza la
entrada con la fecha nueva; nunca se reescribe una antigua.

**Agente (§4.4 y extremo a extremo de §4.3, Bloque 6):** con ``--agent`` no lee
PDF. Cuenta, por conversación, las peticiones al modelo que harían falta (una
por herramienta esperada más la respuesta, con un máximo de 6 por turno) y lo
que lleva cada una: el prefijo (prompt de sistema y herramientas, exacto por
caracteres), el mensaje, el historial y los resultados de las iteraciones
anteriores. Dos escenarios (``AGENT_SCENARIOS``): el central, con el prefijo
en caché, y el pesimista, sin caché, con más iteraciones, resultados más largos
y más salida. ``tools/measure_agent.py`` lo usa antes de gastar::

    uv run python tools/estimate_eval_cost.py --agent ../evals/agent/cases.json
    uv run python tools/estimate_eval_cost.py --agent ../evals/agent/cases.json \
        --retrieval-queries <consultas.json> --repetitions 3

El contenido de ``samples/`` y ``evals/`` es dato de prueba no confiable: esta
herramienta lo lee y lo cuenta, nunca lo interpreta como instrucción.
"""

import argparse
import asyncio
import json
import math
import re
import statistics
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

from pydantic import BaseModel

from kapataz.application.interpretation.interpreter import (
    LlmDocumentInterpreter,
)
from kapataz.application.interpretation.schemas import (
    ClassificationOutput,
    ExtractionOutput,
    output_json_schema,
)
from kapataz.application.ports.ingestion import InterpretationFailedError
from kapataz.application.ports.pseudonymizer import AccountDictionary
from kapataz.application.ports.structured_llm import (
    LlmRoute,
    StructuredRequest,
    render_document,
)
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.content_hash import ContentHash
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import SourceDocument, TextSource
from kapataz.infrastructure.clock import SystemClock
from kapataz.infrastructure.llm.fake_structured import FakeStructuredLlm
from kapataz.infrastructure.pdf.pdfplumber_reader import PdfPlumberReader
from kapataz.infrastructure.pdf.tesseract_ocr import TesseractOcr
from kapataz.infrastructure.privacy.presidio_pseudonymizer import PresidioPseudonymizer
from measure_ingestion import REPO_ROOT, TRUTH_DIR, _build_accounts, _load_truths

# ------------------------------------------------------------------ precios

MTOK: Final = Decimal(1_000_000)


@dataclass(frozen=True, slots=True)
class ModelPrices:
    """Precio en USD por millón de tokens de un modelo, tal como lo publica Anthropic."""

    model: str
    input: Decimal
    cache_write_5m: Decimal
    cache_write_1h: Decimal
    cache_read: Decimal
    output: Decimal
    checked_on: str
    source: str

    def as_record(self) -> dict[str, str]:
        return {key: str(value) for key, value in asdict(self).items()}


PRICING_SOURCE: Final = "https://platform.claude.com/docs/en/about-claude/pricing"
# Una entrada por modelo y fecha de comprobación. ClaudeStructuredLlm usa la
# caché de 5 minutos (cache_control «ephemeral» sin ttl).
PRICES: Final[Mapping[str, ModelPrices]] = {
    "claude-opus-5-5": ModelPrices(
        model="claude-opus-5-5",
        input=Decimal(4),
        cache_write_5m=Decimal(5),
        cache_write_1h=Decimal(8),
        cache_read=Decimal("0.20"),
        output=Decimal(20),
        checked_on="2026-11-28",
        source=PRICING_SOURCE,
    ),
}


def usage_cost(prices: ModelPrices, usage: Mapping[str, int]) -> Decimal:
    """Coste en USD de una respuesta a partir de su ``usage`` (campos de ``LlmUsage``).

    ``input_tokens`` es solo la parte sin caché: la entrada total es la suma de
    los tres campos de entrada (documentación de prompt caching).
    """
    cost = (
        usage.get("input_tokens", 0) * prices.input
        + usage.get("cache_creation_input_tokens", 0) * prices.cache_write_5m
        + usage.get("cache_read_input_tokens", 0) * prices.cache_read
        + usage.get("output_tokens", 0) * prices.output
    )
    return cost / MTOK


def usd(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))


# ------------------------------------------------------------------ salida simulada


def _field(value: object, confidence: str = "alta") -> dict[str, str]:
    return {"valor": "" if value is None else str(value), "confianza": confidence}


def _party(party: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "nombre": _field(party.get("name")),
        "nif": _field(party.get("tax_id")),
        "domicilio": _field(party.get("address")),
    }


def _share(share: Mapping[str, Any] | None) -> dict[str, Any]:
    share = share or {}
    return {"tipo": _field(share.get("rate")), "importe": _field(share.get("amount"))}


def truth_extraction_output(extraction: Mapping[str, Any]) -> dict[str, Any]:
    """La salida de extracción (alias en español) que daría un modelo perfecto, desde la verdad.

    Sirve para estimar los tokens de salida y como respuesta de ``FakeStructuredLlm``
    en las pruebas del arnés. Todo con confianza alta.
    """
    lines = [
        {
            "concepto": _field(line["concept"]),
            "cantidad": _field(line["quantity"]),
            "unidad": _field(line["unit"]),
            "referencia": _field(None),
            "precio_unitario": _field(line["unit_price"]),
            "descuento": _field(line["discount"]),
            "importe": _field(line["amount"]),
            "tipo_iva": _field(line["vat_rate"]),
        }
        for line in extraction["lines"]
    ]
    rows = [
        {"tipo": _field(row["rate"]), "base": _field(row["base"]), "cuota": _field(row["amount"])}
        for row in extraction["vat_breakdown"]
    ]
    return {
        "emisor": _party(extraction["issuer"]),
        "cliente": _party(extraction["customer"]),
        "numero": _field(extraction["number"]),
        "fecha": _field(extraction["date"]),
        "valido_hasta": _field(extraction["valid_until"]),
        "vencimiento": _field(extraction["due_date"]),
        # Sin la clave (verdad anterior al asunto), como si no estuviera impreso.
        "asunto": _field(extraction.get("subject")),
        "lineas": lines,
        "desglose_iva": rows,
        "inversion_sujeto_pasivo": _field("si" if extraction["reverse_charge"] else "no"),
        "retencion_irpf": _share(extraction["withholding"]),
        "retencion_garantia": _share(extraction["guarantee"]),
        "total": _field(extraction["total"]),
        "liquido_a_percibir": _field(extraction["amount_due"]),
        "paginas_con_instrucciones": [],
    }


_SUPPLIER_KINDS: Final = frozenset(kind.value for kind in DocumentKind if kind.is_supplier)


def truth_classification_output(data: Mapping[str, Any]) -> dict[str, Any]:
    label = data["document_type"]
    other = (data.get("other") or {}).get("kind", "no_aplica") if label == "otro" else "no_aplica"
    if other in _SUPPLIER_KINDS:
        # Los documentos de un proveedor tienen clase propia (RN-14).
        label, other = other, "no_aplica"
    return {
        "clase": label,
        "tipo_de_otro": other,
        "paginas_con_instrucciones": [],
    }


def truth_responder(
    data: Mapping[str, Any],
) -> Callable[[StructuredRequest[BaseModel]], BaseModel]:
    """Responde a cada ruta con la salida que da la verdad de referencia del documento."""

    def respond(request: StructuredRequest[BaseModel]) -> BaseModel:
        if request.route is LlmRoute.CLASSIFICATION:
            return ClassificationOutput.model_validate(truth_classification_output(data))
        return ExtractionOutput.model_validate(truth_extraction_output(data["extraction"]))

    return respond


# ------------------------------------------------------------------ tokens

_SPACES = re.compile(r"[ \t]{2,}")
PROSE_CHARS_PER_TOKEN: Final = {"central": 2.3, "pesimista": 1.7}
DATA_CHARS_PER_TOKEN: Final = {"central": 2.0, "pesimista": 1.7}
# Prompt de sistema que inyecta la API para la salida estructurada: sin cifra oficial.
FORMAT_OVERHEAD: Final = {"central": 150, "pesimista": 400}
# Mínimo de tokens para que un prefijo entre en caché en claude-opus-5-5
# (documentación de prompt caching del 28/11/2026). Por debajo, no se cachea y no avisa.
MIN_CACHEABLE_TOKENS: Final = 512
EFFORTS: Final = ("low", "medium", "high", "xhigh")
# Pensamiento adaptativo por llamada (tokens de salida), central y pesimista.
# Supuestos: la documentación no da cifras. Se acotan por el tope de salida
# de cada ruta (4000 y 16 000 tokens, con el pensamiento incluido).
THINKING: Final[dict[str, dict[str, tuple[int, int]]]] = {
    "clasificacion": {
        "low": (50, 300),
        "medium": (250, 800),
        "high": (700, 1_800),
        "xhigh": (1_500, 3_000),
    },
    "extraccion": {
        "low": (300, 1_200),
        "medium": (1_200, 3_000),
        "high": (3_000, 6_500),
        "xhigh": (6_000, 12_000),
    },
}
# Llamadas repetidas por respuesta inválida o cortada (MAX_ATTEMPTS = 2).
RETRY_RATE: Final = {"central": 0.01, "pesimista": 0.05}
# Peticiones en paralelo del arnés: las primeras de cada ruta escriben la caché
# porque la entrada solo existe cuando empieza la primera respuesta.
CACHE_WRITES_PER_RUN: Final = {"central": 4, "pesimista": 10}
SCENARIOS: Final = ("central", "pesimista")


def tokens(text: str, chars_per_token: float) -> int:
    return math.ceil(len(_SPACES.sub(" ", text)) / chars_per_token)


@dataclass
class CallShape:
    """Lo que se envía y lo que se recibe en una llamada, en caracteres."""

    route: str
    system_chars: int
    document_chars: int
    task_chars: int
    schema_chars: int
    output_chars: int
    max_output_tokens: int
    tokens: dict[str, dict[str, int]] = field(default_factory=dict)


@dataclass
class DocumentShape:
    doc_id: str
    document_type: str
    pages: int
    ocr_pages: int
    calls: list[CallShape]
    failure: str | None = None


def _shape(request: StructuredRequest[BaseModel], document: str, output: BaseModel) -> CallShape:
    schema = json.dumps(
        output_json_schema(request.output), ensure_ascii=False, separators=(",", ":")
    )
    output_text = output.model_dump_json(by_alias=True)
    shape = CallShape(
        route=request.route.value,
        system_chars=len(request.system.text),
        document_chars=len(document),
        task_chars=len(request.task.text),
        schema_chars=len(schema),
        output_chars=len(output_text),
        max_output_tokens=request.max_output_tokens,
    )
    for scenario in SCENARIOS:
        prose, data = PROSE_CHARS_PER_TOKEN[scenario], DATA_CHARS_PER_TOKEN[scenario]
        system = tokens(request.system.text, prose)
        format_tokens = tokens(schema, data) + FORMAT_OVERHEAD[scenario]
        cached_format = scenario == "central"
        cacheable = system + (format_tokens if cached_format else 0)
        uncached = (
            tokens(document, data)
            + tokens(request.task.text, prose)
            + (0 if cached_format else format_tokens)
        )
        shape.tokens[scenario] = {
            "cacheable": cacheable if cacheable >= MIN_CACHEABLE_TOKENS else 0,
            "uncached": uncached + (0 if cacheable >= MIN_CACHEABLE_TOKENS else cacheable),
            "output_json": tokens(output_text, data),
        }
    return shape


class _Dictionary:
    def __init__(self, value: AccountDictionary) -> None:
        self._value = value

    async def for_tenant(self, tenant_id: TenantId) -> AccountDictionary:  # noqa: ARG002
        return self._value


def _upload(content: bytes) -> SourceDocument:
    return SourceDocument.upload(
        id=SourceDocumentId(uuid4()),
        tenant_id=TenantId(uuid4()),
        filename="documento.pdf",
        content_hash=ContentHash.of(content),
        at=SystemClock().now(),
    )


async def capture(*, skip_ocr: bool) -> list[DocumentShape]:
    """Las peticiones de cada documento, como las construye la ingesta real, sin Claude."""
    truths = {truth.doc_id: truth for truth in _load_truths()}
    accounts = _build_accounts(list(truths.values()))
    pseudonymizer = PresidioPseudonymizer()
    pseudonymizer.load()
    reader = ReadDocumentText(PdfPlumberReader(), TesseractOcr())
    shapes: list[DocumentShape] = []
    for path in sorted(TRUTH_DIR.glob("*/doc-*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if skip_ocr and data["scanned"]:
            continue
        pdf = (REPO_ROOT / data["pdf"]).read_bytes()
        text = await reader(pdf)
        fake = FakeStructuredLlm(responder=truth_responder(data))
        interpreter = LlmDocumentInterpreter(
            pseudonymizer,
            fake,
            _Dictionary(accounts[truths[data["id"]].professional].dictionary("solo_profesional")),
            SystemClock(),
        )
        document = _upload(pdf).mark_read(TextSource.OCR if text.ocr_pages else TextSource.PDF_TEXT)
        failure = None
        try:
            await interpreter.interpret(document, text)
        except InterpretationFailedError as error:
            failure = error.reason.value
        responder = truth_responder(data)
        calls = [
            _shape(request, render_document(request.document), responder(request))
            for request in fake.requests
        ]
        shapes.append(
            DocumentShape(
                doc_id=data["id"],
                document_type=data["document_type"],
                pages=data["pages"],
                ocr_pages=text.ocr_pages,
                calls=calls,
                failure=failure,
            )
        )
    return shapes


# ------------------------------------------------------------------ coste


def call_cost(
    shape: CallShape, effort: str, scenario: str, prices: ModelPrices, *, cache_hit: bool
) -> tuple[Decimal, dict[str, int]]:
    """Coste estimado de una llamada con la caché leída o escrita, y su ``usage`` estimado."""
    estimate = shape.tokens[scenario]
    central, pessimistic = THINKING[shape.route][effort]
    thinking = central if scenario == "central" else pessimistic
    output = min(estimate["output_json"] + thinking, shape.max_output_tokens)
    usage = {
        "input_tokens": estimate["uncached"],
        "cache_creation_input_tokens": 0 if cache_hit else estimate["cacheable"],
        "cache_read_input_tokens": estimate["cacheable"] if cache_hit else 0,
        "output_tokens": output,
    }
    return usage_cost(prices, usage), usage


def run_cost(
    shapes: Iterable[DocumentShape], effort: str, scenario: str, prices: ModelPrices
) -> dict[str, Any]:
    """Coste de una pasada completa del dataset con un nivel de ``effort``."""
    per_document: list[Decimal] = []
    writes_left = {route.value: CACHE_WRITES_PER_RUN[scenario] for route in LlmRoute}
    totals = {"input_tokens": 0, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}
    totals["output_tokens"] = 0
    for shape in shapes:
        cost = Decimal(0)
        for call in shape.calls:
            hit = writes_left[call.route] <= 0
            writes_left[call.route] -= 1
            one, usage = call_cost(call, effort, scenario, prices, cache_hit=hit)
            cost += one * (1 + Decimal(str(RETRY_RATE[scenario])))
            for key, value in usage.items():
                totals[key] += value
        per_document.append(cost)
    ordered = sorted(per_document)
    return {
        "documentos": len(per_document),
        "coste": sum(per_document, Decimal(0)),
        "por_documento_media": sum(per_document, Decimal(0)) / len(per_document),
        "por_documento_p50": Decimal(str(statistics.median(ordered))),
        "por_documento_p95": ordered[math.ceil(0.95 * len(ordered)) - 1],
        "tokens": totals,
    }


@dataclass(frozen=True, slots=True)
class Option:
    """Una opción de presupuesto: pasadas completas por nivel (la variante cuenta como una)."""

    name: str
    description: str
    runs: tuple[tuple[str, int], ...]


def options(chosen: str) -> list[Option]:
    """Las opciones A, B y C de la fase 6, con ``chosen`` como nivel que se confirma."""
    sweep = (("low", 1), ("medium", 1), ("high", 1))
    confirm = ((chosen, 2), (chosen, 1))  # 2 repeticiones más y la variante sin seudónimos
    return [
        Option(
            "A",
            f"low, medium y high ×1; {chosen} ×2 más; variante sin seudónimos con {chosen}",
            sweep + confirm,
        ),
        Option("B", "medium ×3 y variante sin seudónimos con medium", (("medium", 4),)),
        Option("C", f"A más xhigh ×1 (elegido: {chosen})", (*sweep, ("xhigh", 1), *confirm)),
    ]


MARGIN: Final = Decimal("0.30")


def budget(shapes: list[DocumentShape], prices: ModelPrices) -> dict[str, Any]:
    by_level = {
        scenario: {effort: run_cost(shapes, effort, scenario, prices) for effort in EFFORTS}
        for scenario in SCENARIOS
    }
    table = []
    for chosen in ("medium", "high"):
        for option in options(chosen):
            if option.name == "B" and chosen != "medium":
                continue
            row: dict[str, Any] = {"opcion": option.name, "descripcion": option.description}
            for scenario in SCENARIOS:
                cost = sum(
                    (by_level[scenario][level]["coste"] * count for level, count in option.runs),
                    Decimal(0),
                )
                row[scenario] = usd(cost)
                row[f"{scenario}_con_margen"] = usd(cost * (1 + MARGIN))
            row["pasadas"] = sum(count for _, count in option.runs)
            table.append(row)
    return {"por_nivel": by_level, "opciones": table}


# ------------------------------------------------------------------ agente (§4.4)


@dataclass(frozen=True, slots=True)
class AgentScenario:
    """Supuestos de una conversación del agente. La primera ejecución de pago los sustituye."""

    chars_per_token: float
    # Peticiones de más en cada turno, además de una por herramienta esperada y la respuesta.
    extra_requests: int
    # Caracteres de cada resultado de herramienta, ya delimitado y seudonimizado.
    result_chars: int
    # Salida de cada petición, con el pensamiento adaptativo (no se puede apagar).
    output_tokens: int
    # La respuesta visible, que vuelve en el historial del turno siguiente.
    answer_chars: int
    # El prefijo (sistema y herramientas) se lee de la caché tras la primera escritura.
    cached_prefix: bool


AGENT_SCENARIOS: Final[Mapping[str, AgentScenario]] = {
    "central": AgentScenario(
        chars_per_token=2.3,
        extra_requests=0,
        result_chars=1_500,
        output_tokens=600,
        answer_chars=600,
        cached_prefix=True,
    ),
    "pesimista": AgentScenario(
        chars_per_token=1.7,
        extra_requests=2,
        result_chars=6_000,
        output_tokens=1_500,
        answer_chars=1_200,
        cached_prefix=False,
    ),
}
AGENT_MAX_REQUESTS: Final = 6
# La fecha de hoy que se añade al mensaje y el marco de cada mensaje.
AGENT_MESSAGE_OVERHEAD: Final = 150


@dataclass(frozen=True, slots=True)
class AgentConversation:
    """Lo que hace falta de un caso para estimarlo: sus mensajes y cuántas herramientas espera."""

    turns: tuple[str, ...]
    expected_tools: int


def agent_prefix_chars() -> int:
    """Caracteres del prefijo del chat: el prompt de sistema y las herramientas, como se envían."""
    from kapataz.application.agent.prompts import agent_system_prompt  # noqa: PLC0415
    from kapataz.application.agent.tool_specs import tool_definitions  # noqa: PLC0415
    from kapataz.domain.assistant.policy import AgentRoute  # noqa: PLC0415

    tools = json.dumps(
        [
            {"name": t.name, "description": t.description, "input_schema": dict(t.input_schema)}
            for t in tool_definitions(AgentRoute.CHAT)
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return len(agent_system_prompt(AgentRoute.CHAT).text) + len(tools)


def agent_conversation_usage(
    conversation: AgentConversation, prefix_chars: int, scenario: AgentScenario
) -> dict[str, int]:
    """Tokens estimados de una conversación, sin la escritura de la caché (es una por pasada)."""
    per_turn_tools = math.ceil(conversation.expected_tools / max(len(conversation.turns), 1))
    requests = min(AGENT_MAX_REQUESTS, per_turn_tools + 1 + scenario.extra_requests)
    prefix = math.ceil(prefix_chars / scenario.chars_per_token)
    result = math.ceil(scenario.result_chars / scenario.chars_per_token)
    answer = math.ceil(scenario.answer_chars / scenario.chars_per_token)
    usage = {"input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0}
    history = 0
    for message in conversation.turns:
        own = math.ceil(len(message) / scenario.chars_per_token) + AGENT_MESSAGE_OVERHEAD
        carried = 0
        for request in range(requests):
            usage["input_tokens"] += own + history + carried
            key = "cache_read_input_tokens" if scenario.cached_prefix else "input_tokens"
            usage[key] += prefix
            usage["output_tokens"] += scenario.output_tokens
            if request < requests - 1:
                # La respuesta con las llamadas y sus resultados vuelven en la siguiente.
                carried += scenario.output_tokens + result
        history += own + answer
    return usage


def agent_budget(
    conversations: Sequence[AgentConversation],
    *,
    repetitions: int,
    prices: ModelPrices,
    prefix_chars: int | None = None,
) -> dict[str, Any]:
    """Coste de ``repetitions`` pasadas de las conversaciones, por escenario y con margen."""
    prefix_chars = agent_prefix_chars() if prefix_chars is None else prefix_chars
    result: dict[str, Any] = {
        "conversaciones": len(conversations),
        "repeticiones": repetitions,
        "caracteres_del_prefijo": prefix_chars,
    }
    for name, scenario in AGENT_SCENARIOS.items():
        totals = {
            "input_tokens": 0,
            "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": 0,
            "output_tokens": 0,
        }
        per_conversation = []
        for conversation in conversations:
            usage = agent_conversation_usage(conversation, prefix_chars, scenario)
            per_conversation.append(usage_cost(prices, usage))
            for key, value in usage.items():
                totals[key] += value * repetitions
        if scenario.cached_prefix:
            # Una escritura de la caché por pasada: las lecturas la mantienen viva.
            prefix = math.ceil(prefix_chars / scenario.chars_per_token)
            totals["cache_creation_input_tokens"] += prefix * repetitions
            totals["cache_read_input_tokens"] -= prefix * repetitions
        cost = usage_cost(prices, totals) * (1 + Decimal(str(RETRY_RATE[name])))
        result[name] = {
            "coste": cost,
            "coste_con_margen": cost * (1 + MARGIN),
            "por_conversacion_media": (
                sum(per_conversation, Decimal(0)) / len(per_conversation)
                if per_conversation
                else Decimal(0)
            ),
            # La más cara, con los reintentos: el corte por presupuesto la usa
            # antes de que haya ninguna real con la que comparar (S6-01).
            "por_conversacion_maxima": max(per_conversation, default=Decimal(0))
            * (1 + Decimal(str(RETRY_RATE[name]))),
            "tokens": totals,
        }
    return result


def agent_conversations(cases_path: Path) -> list[AgentConversation]:
    """Las conversaciones de ``evals/agent/cases.json``: sus mensajes y cuántas llamadas.

    Una herramienta con varias llamadas esperadas (una lista en
    ``expected_params``) cuenta una petición por llamada, como en
    ``measure_agent.expected_calls``.
    """
    data = json.loads(cases_path.read_text(encoding="utf-8"))
    return [
        AgentConversation(
            turns=tuple(str(turn) for turn in case["turns"]),
            expected_tools=len(case["expected_tools"])
            + sum(
                len(calls) - 1
                for calls in (case.get("expected_params") or {}).values()
                if isinstance(calls, list)
            ),
        )
        for case in data["cases"]
    ]


def retrieval_conversations(path: Path, template: str) -> list[AgentConversation]:
    """Una conversación de un turno por consulta de recuperación, con su búsqueda."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return [
        AgentConversation(turns=(template.format(consulta=query["text"]),), expected_tools=1)
        for query in data["queries"]
    ]


def _print_agent(result: Mapping[str, Any]) -> None:
    print(
        f"Agente: {result['conversaciones']} conversaciones × {result['repeticiones']} "
        f"repeticiones; prefijo de {result['caracteres_del_prefijo']} caracteres"
    )
    for scenario in AGENT_SCENARIOS:
        entry = result[scenario]
        print(
            f"  {scenario:9} {usd(entry['coste'])} USD"
            f" (con margen {usd(entry['coste_con_margen'])});"
            f" por conversación {usd(entry['por_conversacion_media'])}; tokens {entry['tokens']}"
        )


# ------------------------------------------------------------------ informe


def _means(shapes: list[DocumentShape]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for route in (LlmRoute.CLASSIFICATION.value, LlmRoute.EXTRACTION.value):
        calls = [call for shape in shapes for call in shape.calls if call.route == route]
        entry: dict[str, Any] = {"llamadas": len(calls)}
        if calls:
            entry["caracteres"] = {
                key: round(statistics.mean(getattr(call, key) for call in calls))
                for key in (
                    "system_chars",
                    "document_chars",
                    "task_chars",
                    "schema_chars",
                    "output_chars",
                )
            }
            for scenario in SCENARIOS:
                entry[scenario] = {
                    key: round(statistics.mean(call.tokens[scenario][key] for call in calls))
                    for key in ("cacheable", "uncached", "output_json")
                }
                entry[scenario]["output_json_max"] = max(
                    call.tokens[scenario]["output_json"] for call in calls
                )
        result[route] = entry
    return result


def _jsonable(value: object) -> object:
    if isinstance(value, Decimal):
        return usd(value)
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    return value


def report(shapes: list[DocumentShape], model: str) -> dict[str, Any]:
    prices = PRICES[model]
    return {
        "modelo_de_precios": prices.as_record(),
        "documentos": len(shapes),
        "fallidos": [shape.doc_id for shape in shapes if shape.failure],
        "paginas_ocr": sum(shape.ocr_pages for shape in shapes),
        "llamadas": sum(len(shape.calls) for shape in shapes),
        "medias": _means(shapes),
        "supuestos": {
            "caracteres_por_token_prosa": PROSE_CHARS_PER_TOKEN,
            "caracteres_por_token_datos": DATA_CHARS_PER_TOKEN,
            "prompt_de_formato": FORMAT_OVERHEAD,
            "pensamiento": THINKING,
            "reintentos": RETRY_RATE,
            "escrituras_de_cache_por_pasada_y_ruta": CACHE_WRITES_PER_RUN,
            "margen": str(MARGIN),
        },
        "presupuesto": _jsonable(budget(shapes, prices)),
    }


def _print(result: dict[str, Any]) -> None:
    print(f"Documentos: {result['documentos']} | llamadas: {result['llamadas']}")
    print(f"Fallidos: {result['fallidos'] or 'ninguno'} | páginas por OCR: {result['paginas_ocr']}")
    for route, entry in result["medias"].items():
        print(f"\n{route} ({entry['llamadas']} llamadas), caracteres medios: {entry['caracteres']}")
        for scenario in SCENARIOS:
            print(f"  {scenario}: {entry[scenario]}")
    print("\nCoste por pasada completa (USD):")
    for scenario, levels in result["presupuesto"]["por_nivel"].items():
        for level, cost in levels.items():
            print(
                f"  {scenario:9} {level:6} pasada {cost['coste']:>9} | por documento "
                f"media {cost['por_documento_media']} p50 {cost['por_documento_p50']} "
                f"p95 {cost['por_documento_p95']}"
            )
    print("\nOpciones (USD; con margen del 30 %):")
    for row in result["presupuesto"]["opciones"]:
        print(
            f"  {row['opcion']} ({row['pasadas']} pasadas) {row['descripcion']}: central "
            f"{row['central']} -> {row['central_con_margen']}; pesimista {row['pesimista']} -> "
            f"{row['pesimista_con_margen']}"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--skip-ocr", action="store_true", help="omite los PDF escaneados")
    parser.add_argument("--json", type=Path, help="fichero JSON con el informe y el detalle")
    parser.add_argument("--model", default="claude-opus-5-5", help="modelo de la tabla de precios")
    parser.add_argument(
        "--agent", type=Path, help="estima el agente (§4.4) con este cases.json, sin leer PDF"
    )
    parser.add_argument(
        "--retrieval-queries",
        type=Path,
        help="con --agent, suma las consultas de recuperación de extremo a extremo (§4.3)",
    )
    parser.add_argument("--repetitions", type=int, default=3, help="pasadas (con --agent)")
    args = parser.parse_args(argv)
    if args.model not in PRICES:
        print(f"No hay precios para {args.model}.", file=sys.stderr)
        return 2
    if args.agent is not None:
        # El mismo texto que manda measure_agent.py (RETRIEVAL_TEMPLATE).
        from measure_agent import RETRIEVAL_TEMPLATE  # noqa: PLC0415

        conversations = agent_conversations(args.agent)
        if args.retrieval_queries is not None:
            conversations += retrieval_conversations(args.retrieval_queries, RETRIEVAL_TEMPLATE)
        estimate = agent_budget(
            conversations, repetitions=args.repetitions, prices=PRICES[args.model]
        )
        _print_agent(estimate)
        if args.json is not None:
            args.json.write_text(
                json.dumps(_jsonable(estimate), ensure_ascii=False, indent=2), encoding="utf-8"
            )
        return 0
    shapes = asyncio.run(capture(skip_ocr=args.skip_ocr))
    result = report(shapes, args.model)
    _print(result)
    if args.json is not None:
        result["detalle"] = [asdict(shape) for shape in shapes]
        args.json.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
