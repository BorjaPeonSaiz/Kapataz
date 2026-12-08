"""LlmDocumentInterpreter: clasificar y extraer un documento leído (RF-IN-02 a RF-IN-05).

Implementa ``DocumentInterpreterPort`` para la tarea de la cola (ADR-026):

1. **Reglas locales de inyección** sobre el texto leído (``suspicious``).
2. **Seudonimizar** cada página con el diccionario de la cuenta y una tabla
   de equivalencias propia del documento (ADR-030). Si falla, no se envía
   nada: ``pseudonymization_failed`` (RN-11, fallo cerrado).
3. **Clasificar** (ruta ``clasificacion``), salvo que el usuario haya fijado
   la clase al rescatar un descartado. Un «otro» se descarta con su clase.
4. **Extraer** (ruta ``extraccion``) con salida estructurada.
5. **Restituir y convertir** la salida al dominio (``mapping``). Los motivos
   de revisión, la validación aritmética incluida, los calcula el dominio al
   registrar la extracción (RN-02).
6. **Situar** cada campo en el PDF con las cajas de las palabras leídas
   (``locations``), para resaltarlo en la revisión (RF-IN-06). Las cajas y los
   metadatos del PDF nunca se envían al modelo.

La tabla de equivalencias vive lo que dura la llamada: no se guarda ni se
registra. Reintento acotado: una respuesta fuera del esquema o cortada se
pregunta una vez más (con el doble de tokens si se cortó); después, el fallo
pasa a la cola con su motivo, que decide si se reintenta más tarde.

Tope de entrada (LLM10, ADR-028): un documento con más de
``MAX_DOCUMENT_CHARS`` caracteres falla con ``too_large`` sin llamar a Claude,
antes de seudonimizar (texto leído) y otra vez sobre lo que se enviaría (las
páginas seudonimizadas y delimitadas). Es definitivo: el mismo PDF tendrá el
mismo texto.
"""

from collections.abc import Callable
from typing import Final
from uuid import UUID, uuid4

from pydantic import BaseModel

from kapataz.application.interpretation.account_dictionary import AccountDictionarySource
from kapataz.application.interpretation.locations import locate_fields
from kapataz.application.interpretation.mapping import ExtractionMappingError, to_extraction
from kapataz.application.interpretation.pages import pseudonymize_pages
from kapataz.application.interpretation.prompts import (
    classification_prompt,
    classification_task,
    extraction_prompt,
    extraction_task,
)
from kapataz.application.interpretation.schemas import (
    NOT_APPLICABLE,
    ClassificationOutput,
    ExtractionOutput,
)
from kapataz.application.interpretation.suspicious import local_findings, merged, model_findings
from kapataz.application.ports.ingestion import (
    DiscardAsOther,
    ExtractedDocument,
    Interpretation,
    InterpretationFailedError,
)
from kapataz.application.ports.llm import LlmUnavailableError
from kapataz.application.ports.pdf import DocumentText
from kapataz.application.ports.pseudonymizer import (
    AliasTable,
    PseudonymizationError,
    PseudonymizerPort,
)
from kapataz.application.ports.structured_llm import (
    DocumentPagePrompt,
    GlobalLimitReachedError,
    LlmInvalidOutputError,
    LlmLimitReachedError,
    LlmRefusalError,
    LlmRequestError,
    LlmRoute,
    StructuredLlmPort,
    StructuredRequest,
    SystemPrompt,
    TaskInstruction,
    render_document,
)
from kapataz.domain.clock import Clock
from kapataz.domain.documents.errors import InvalidExtractionError
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.ids import ExtractionId
from kapataz.domain.documents.source_document import (
    FailureReason,
    OtherDocumentKind,
    SourceDocument,
)

# Tope de salida, con el pensamiento adaptativo incluido (claude-opus-5-5 no
# lo deja apagar). La clasificación devuelve tres campos; una extracción de
# dos páginas con veinte líneas ronda los 3000 tokens de JSON.
CLASSIFICATION_MAX_TOKENS: Final = 4_000
EXTRACTION_MAX_TOKENS: Final = 16_000
# Un intento más ante una respuesta inválida, y no más: cada uno se paga.
MAX_ATTEMPTS: Final = 2
# Caracteres del documento que se envía a Claude (LLM10, ADR-028). Los 156 PDF
# del dataset de evaluación tienen entre 546 y 3979 (mediana, unos 1050), ya
# seudonimizados y delimitados; una página A4 densa, unos 6000. 60 000 son 15
# veces el mayor del dataset y unas diez páginas densas: holgado para una
# factura o un presupuesto, y unos 40 000 tokens de entrada como mucho por
# llamada (con 1,5 caracteres por token, ``metering``). Lo que lee el PDF
# admite 50 páginas de 50 000 caracteres (``PdfLimits``): sin este tope, una
# sola llamada podría llevar cientos de miles de tokens.
MAX_DOCUMENT_CHARS: Final = 60_000


class LlmDocumentInterpreter:
    def __init__(
        self,
        pseudonymizer: PseudonymizerPort,
        llm: StructuredLlmPort,
        dictionaries: AccountDictionarySource,
        clock: Clock,
        *,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._pseudonymizer = pseudonymizer
        self._llm = llm
        self._dictionaries = dictionaries
        self._clock = clock
        self._new_id = new_id

    async def interpret(self, document: SourceDocument, text: DocumentText) -> Interpretation:
        # Antes de seudonimizar: un texto enorme tampoco pasa por Presidio.
        _check_size(sum(len(page.text) for page in text.pages))
        local = local_findings(text)
        dictionary = await self._dictionaries.for_tenant(document.tenant_id)
        aliases = AliasTable()
        try:
            pages = await pseudonymize_pages(
                self._pseudonymizer, text, dictionary=dictionary, aliases=aliases
            )
        except PseudonymizationError as error:
            raise InterpretationFailedError(FailureReason.PSEUDONYMIZATION_FAILED) from error
        # Y sobre lo que se enviaría: los seudónimos pueden alargar el texto.
        _check_size(len(render_document(pages)))

        kind = document.kind
        flagged: list[int] = []
        if kind not in (DocumentKind.INVOICE, DocumentKind.QUOTE):
            classification = await self._ask(
                LlmRoute.CLASSIFICATION,
                classification_prompt().system,
                classification_task(),
                pages,
                ClassificationOutput,
                CLASSIFICATION_MAX_TOKENS,
            )
            flagged.extend(classification.instruction_pages)
            if classification.document_class == "otro":
                return DiscardAsOther(_other_kind(classification.other_kind))
            kind = DocumentKind(classification.document_class)

        extracted = await self._ask(
            LlmRoute.EXTRACTION,
            extraction_prompt().system,
            extraction_task(kind),
            pages,
            ExtractionOutput,
            EXTRACTION_MAX_TOKENS,
        )
        flagged.extend(extracted.instruction_pages)
        try:
            extraction = to_extraction(
                extracted,
                kind=kind,
                aliases=aliases,
                extraction_id=ExtractionId(self._new_id()),
                created_at=self._clock.now(),
            )
        except (ExtractionMappingError, InvalidExtractionError) as error:
            raise InterpretationFailedError(FailureReason.INVALID_EXTRACTION) from error
        return ExtractedDocument(
            extraction=locate_fields(extraction, text),
            suspicious_content=merged(local, model_findings(text, flagged)),
        )

    async def _ask[T: BaseModel](
        self,
        route: LlmRoute,
        system: SystemPrompt,
        task: TaskInstruction,
        pages: tuple[DocumentPagePrompt, ...],
        output: type[T],
        max_tokens: int,
    ) -> T:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            request = StructuredRequest(
                route=route,
                system=system,
                document=pages,
                task=task,
                output=output,
                max_output_tokens=max_tokens,
            )
            try:
                return (await self._llm.generate(request)).output
            except LlmInvalidOutputError as error:
                if attempt == MAX_ATTEMPTS:
                    raise InterpretationFailedError(FailureReason.INVALID_EXTRACTION) from error
                if error.truncated:
                    max_tokens *= 2
            except LlmRefusalError as error:
                raise InterpretationFailedError(FailureReason.INVALID_EXTRACTION) from error
            except GlobalLimitReachedError as error:
                # El tope global de la plataforma no es el límite de la cuenta,
                # que no lo ha gastado: «la IA no está disponible», como en el
                # chat (Borja, 08/12/2026). La cola lo repite unas pocas veces
                # sin llamar a Claude ni contar uso; después, se reintenta a mano.
                raise InterpretationFailedError(FailureReason.AI_UNAVAILABLE) from error
            except LlmLimitReachedError as error:
                raise InterpretationFailedError(FailureReason.AI_LIMIT_REACHED) from error
            except LlmUnavailableError as error:
                raise InterpretationFailedError(FailureReason.AI_UNAVAILABLE) from error
            except LlmRequestError as error:
                # Un 400 es un fallo nuestro (la petición está mal hecha): al
                # repetirla fallaría igual, y la clasificación ya pagada se
                # pagaría otra vez. No se reintenta solo; el usuario puede
                # hacerlo a mano cuando esté corregido. El log del adaptador
                # dice que fue un 400 (``llm_error``).
                raise InterpretationFailedError(FailureReason.INVALID_EXTRACTION) from error
        msg = "El bucle de intentos siempre devuelve o lanza."  # pragma: no cover
        raise AssertionError(msg)  # pragma: no cover


def _check_size(chars: int) -> None:
    if chars > MAX_DOCUMENT_CHARS:
        raise InterpretationFailedError(FailureReason.TOO_LARGE)


def _other_kind(label: str) -> OtherDocumentKind:
    if label == NOT_APPLICABLE:
        # «otro» sin decir cuál: no se descarta con una clase inventada.
        return OtherDocumentKind.UNKNOWN
    return OtherDocumentKind(label)
