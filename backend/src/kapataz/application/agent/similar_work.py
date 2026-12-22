"""``buscar_trabajos_similares``: trabajos parecidos, con la búsqueda híbrida (RF-CO-04).

Busca en el histórico importado, en los presupuestos enviados con la app y en
las facturas completas y finales que ha emitido. Un presupuesto de la app sale
con su propia referencia (``p1``, no ``d1``), la misma que da
``listar_presupuestos``, y sirve como ``presupuesto_parecido`` en
``proponer_presupuesto`` (RF-PR-02). Una factura de la app sale como ``f1``,
igual que en ``listar_facturas``; si viene de un presupuesto, lleva también la
referencia de ese presupuesto, para que el modelo sepa que son la misma obra y
pueda usarlo en una propuesta (Borja, 17/12/2026).

El orquestador ya ha validado la ``descripcion`` y le ha restituido los
seudónimos de nombre y de lugar (P-06): aquí se busca con el texto real, en
la cuenta de la sesión (``ToolContext``), nunca en una que diga el modelo.

- **Límites** (S5-04): como mucho ``per_turn`` búsquedas por turno y
  ``per_hour`` por cuenta en la última hora, contadas en ``agent_steps``.
  Pasado el límite, el modelo recibe un error y responde con lo que tiene.
- **Hasta 5 documentos**, con sus fragmentos (como mucho
  ``MAX_FRAGMENTS``): el texto del documento es de terceros
  (``UntrustedText``) y va delimitado como dato y seudonimizado por el
  orquestador. Los fragmentos no se recortan: un corte a mitad de un nombre
  podría dejar un trozo que el seudonimizador ya no reconoce.
- **Importes:** la base imponible aprobada de cada fragmento, como ``Money``
  (el orquestador la convierte en marcador, RN-02).
- **Contenido sospechoso** (S5-07): si el documento de origen lo tiene, el
  documento lo dice y el resultado va marcado; el resto de la conversación no
  admite escrituras (ADR-019, S6-06).
- **«No hay datos»** (hueco 22, RF-CO-06): la búsqueda híbrida siempre trae
  algo, también cuando no hay nada parecido, y casi siempre solo por
  vectores. Un documento que llega **solo por vectores** y con una similitud
  por debajo de ``min_vector_similarity`` no se devuelve; uno que coincide
  por texto se queda siempre. Si no queda ninguno, el resultado lo dice.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Final

from kapataz.application.agent.executors import ToolContext
from kapataz.application.agent.references import DocumentType, EntityInfo, EntityRef, RefKind
from kapataz.application.agent.results import (
    ToolExecutionError,
    ToolOutput,
    ToolValue,
    UntrustedText,
)
from kapataz.application.agent.tool_specs import SimilarWorkArgs, ToolArguments
from kapataz.application.ports.agent import AgentTraceStore
from kapataz.application.ports.search import (
    ChunkKind,
    SearchHit,
    SearchOrigin,
    SearchPort,
    SearchQuery,
)
from kapataz.domain.assistant.tools import ToolName

MAX_DOCUMENTS: Final = 5
MAX_FRAGMENTS: Final = 3
SEARCHES_PER_TURN: Final = 3
SEARCHES_PER_HOUR: Final = 60
# Calibrado con las 60 consultas de desarrollo y jina-embeddings-v2-base-es (hueco 22,
# fase 2.3 del Bloque 6; docs/04 §7.6): la paráfrasis buena más floja que solo llega
# por vectores tiene 0,1575 de similitud, y la regla, fijada antes de medir, deja el
# umbral 0,02 por debajo, a la centésima. No pierde ningún relevante, pero tampoco
# vacía ninguna de las consultas sin relevantes (su similitud máxima va de 0,15 a
# 0,50): con este modelo, ningún umbral fijo separa las dos cosas. Solo quita lo muy
# lejano; «no hay ningún trabajo parecido» lo decide sobre todo el modelo, que ve
# los fragmentos. Depende del modelo de embeddings: al cambiarlo, se recalibra.
# Aprobado por Borja (08/12/2026).
DEFAULT_MIN_VECTOR_SIMILARITY: Final[float | None] = 0.13

TOO_MANY_IN_TURN: Final = "Ya se ha buscado {limit} veces en este turno: responde con lo que hay."
TOO_MANY_IN_HOUR: Final = (
    "Se ha llegado al máximo de búsquedas del histórico por hora de la cuenta. "
    "Dile al autónomo que lo intente más tarde."
)
NO_RESULTS: Final = (
    "No hay ningún trabajo parecido en el histórico importado ni en los presupuestos y las "
    "facturas de la app."
)

_KINDS: Final = {"factura": "factura", "presupuesto": "presupuesto"}
_DOCUMENT_TYPES: Final = {"factura": DocumentType.INVOICE, "presupuesto": DocumentType.QUOTE}
_REF_KINDS: Final = {
    SearchOrigin.HISTORICAL: RefKind.DOCUMENT,
    SearchOrigin.APP_QUOTE: RefKind.QUOTE,
    SearchOrigin.APP_INVOICE: RefKind.INVOICE,
}
_PARTS: Final = {ChunkKind.DOCUMENT: "documento", ChunkKind.LINE: "linea"}


@dataclass(frozen=True, slots=True)
class SimilarWorkLimits:
    per_turn: int = SEARCHES_PER_TURN
    per_hour: int = SEARCHES_PER_HOUR
    min_vector_similarity: float | None = DEFAULT_MIN_VECTOR_SIMILARITY

    def __post_init__(self) -> None:
        if self.per_turn < 1 or self.per_hour < 1:
            msg = "Los límites de la búsqueda son positivos."
            raise ValueError(msg)
        if self.min_vector_similarity is not None and not -1 <= self.min_vector_similarity <= 1:
            msg = "La similitud coseno va de -1 a 1."
            raise ValueError(msg)


class SimilarWorkExecutor:
    """``ToolExecutor`` de ``buscar_trabajos_similares``."""

    def __init__(
        self,
        search: SearchPort,
        traces: AgentTraceStore,
        limits: SimilarWorkLimits | None = None,
    ) -> None:
        self._search = search
        self._traces = traces
        self._limits = limits or SimilarWorkLimits()

    async def execute(self, context: ToolContext, arguments: ToolArguments) -> ToolOutput:
        if not isinstance(arguments, SimilarWorkArgs):
            msg = "Parámetros de otra herramienta."
            raise TypeError(msg)
        # ``calls`` ya cuenta esta llamada.
        if context.calls.get(ToolName.SEARCH_SIMILAR_WORK, 0) > self._limits.per_turn:
            raise ToolExecutionError(TOO_MANY_IN_TURN.format(limit=self._limits.per_turn))
        # La traza aún no tiene esta llamada: se guarda al terminarla.
        done = await self._traces.count_tool_calls(
            context.tenant_id,
            ToolName.SEARCH_SIMILAR_WORK,
            since=context.now - timedelta(hours=1),
        )
        if done >= self._limits.per_hour:
            raise ToolExecutionError(TOO_MANY_IN_HOUR)
        result = await self._search.search(
            context.tenant_id, SearchQuery(text=arguments.descripcion, limit=MAX_DOCUMENTS)
        )
        threshold = self._limits.min_vector_similarity
        hits = [hit for hit in result.hits if is_relevant(hit, threshold)]
        if not hits:
            return ToolOutput({"resultado": NO_RESULTS, "documentos": []})
        return ToolOutput(
            {"documentos": [_document(hit) for hit in hits]},
            row_count=len(hits),
            suspicious=any(hit.suspicious for hit in hits),
        )


def is_relevant(hit: SearchHit, threshold: float | None) -> bool:
    """Si un documento cuenta como parecido (hueco 22). Suelta para poder calibrarla.

    Coincide por texto, o llega solo por vectores con similitud ≥ ``threshold``.
    Sin umbral, todos cuentan.
    """
    if threshold is None or hit.text_rank is not None:
        return True
    return hit.vector_similarity is not None and hit.vector_similarity >= threshold


def _document(hit: SearchHit) -> Mapping[str, ToolValue]:
    if hit.text_rank is not None and hit.vector_rank is not None:
        match = "texto_y_significado"
    elif hit.text_rank is not None:
        match = "texto"
    else:
        match = "significado"
    document: dict[str, ToolValue] = {
        # El número, solo el de un presupuesto o una factura de la app: del importado
        # la búsqueda no lo trae. El nombre del cliente sale del turno si otra
        # herramienta lo devolvió (``RefTable.entities``).
        "documento": EntityRef(
            _REF_KINDS[hit.origin],
            hit.document_id,
            EntityInfo(
                number=hit.quote_number or hit.invoice_number,
                issue_date=hit.issue_date,
                document_type=_DOCUMENT_TYPES.get(hit.document_kind.value),
                customer_id=hit.customer_id,
                quote_status=None if hit.quote_status is None else hit.quote_status.value,
            ),
        ),
        "tipo": _KINDS.get(hit.document_kind.value, "otro"),
        "cliente": EntityRef(RefKind.CUSTOMER, hit.customer_id),
        "fecha": hit.issue_date,
        "coincide_por": match,
        "contenido_sospechoso": hit.suspicious,
        "fragmentos": [
            {
                "parte": _PARTS[chunk.kind],
                "base_imponible": chunk.amount,
                "texto": UntrustedText(chunk.text),
            }
            for chunk in hit.chunks[:MAX_FRAGMENTS]
        ],
    }
    if hit.invoice_quote_id is not None:
        # La misma obra puede salir también como presupuesto (Borja, 17/12/2026).
        document["presupuesto"] = EntityRef(RefKind.QUOTE, hit.invoice_quote_id)
    return document
