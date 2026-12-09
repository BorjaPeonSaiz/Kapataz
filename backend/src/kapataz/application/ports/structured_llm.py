"""StructuredLlmPort: el modelo de lenguaje con salida estructurada (ADR-005, ADR-019, ADR-030).

Es la puerta de la clasificación (RF-IN-02) y de la extracción (RF-IN-03,
RF-IN-04) hacia Claude. El chat va por ``LlmPort`` (``application.ports.llm``),
que reutiliza de aquí las rutas, el ``effort``, el prompt de sistema, los
tokens y los errores.

- **Solo texto seudonimizado (RN-11, ADR-030):** el documento llega como
  páginas de ``SanitizedPrompt``, que solo acuña el seudonimizador. El
  puerto no acepta ``str`` ni ``bytes``: a Claude no llega un PDF, una imagen
  ni un texto sin seudonimizar.
- **Instrucciones nuestras, aparte (ADR-019):** el prompt de sistema y la
  tarea salen de ficheros versionados (``SystemPrompt`` y ``TaskInstruction``)
  y nunca llevan datos del documento ni del usuario. El documento va
  delimitado y marcado como dato (``render_document``), en el mensaje del
  usuario, nunca en el de sistema.
- **El modelo no se elige aquí:** ``route`` dice qué ruta es, y el adaptador
  lee el modelo y el ``effort`` de esa ruta en ``platform_settings``
  (``AiSettingsPort``). Solo los cambia el superadministrador (RF-SA-02).
- **Salida no confiable:** el adaptador valida la respuesta con el modelo
  Pydantic de ``output`` y lanza un error tipado si no cuadra. Quien llama
  vuelve a validar cada valor antes de llevarlo al dominio.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final, Protocol

from pydantic import BaseModel

from kapataz.application.data_tags import neutralize_tags, tag_lookalike
from kapataz.application.ports.pseudonymizer import SanitizedPrompt
from kapataz.domain.documents.source_document import TextSource


class LlmRoute(StrEnum):
    """Ruta que usa Claude. Cada una tiene su ``effort`` en ``platform_settings`` (ADR-005)."""

    CHAT = "chat"
    CLASSIFICATION = "clasificacion"
    EXTRACTION = "extraccion"


class Effort(StrEnum):
    """Niveles de ``output_config.effort`` de la API de Claude (documentación del 24/11/2026)."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    XHIGH = "xhigh"
    MAX = "max"


@dataclass(frozen=True, slots=True)
class AiRouteSettings:
    """Modelo y ``effort`` de una ruta, tal como los fijó el superadministrador."""

    model: str
    effort: Effort


class AiSettingsPort(Protocol):
    async def for_route(self, route: LlmRoute) -> AiRouteSettings | None:
        """Modelo y ``effort`` de la ruta; None si el superadministrador aún no los ha fijado.

        Se lee en cada petición: un cambio vale desde la siguiente, sin reiniciar.
        """
        ...


@dataclass(frozen=True, slots=True)
class SystemPrompt:
    """Prompt de sistema de una ruta, leído de su fichero versionado (ADR-019).

    ``fingerprint`` es la huella de docs/04 §3.6: el prompt más el esquema de
    salida. No lleva datos del usuario ni secretos (LLM07).
    """

    name: str
    version: str
    text: str
    fingerprint: str

    def __repr__(self) -> str:
        return f"SystemPrompt(name={self.name!r}, version={self.version!r})"


@dataclass(frozen=True, slots=True)
class TaskInstruction:
    """La petición concreta, después del documento. Sale del mismo fichero que el prompt.

    Solo admite valores de listas cerradas (la clase del documento), nunca
    texto del documento ni del usuario.
    """

    text: str

    def __repr__(self) -> str:
        return f"TaskInstruction(chars={len(self.text)})"


@dataclass(frozen=True, slots=True)
class DocumentPagePrompt:
    """Una página del documento, ya seudonimizada."""

    number: int
    source: TextSource
    text: SanitizedPrompt


@dataclass(frozen=True, slots=True)
class StructuredRequest[T: BaseModel]:
    route: LlmRoute
    system: SystemPrompt
    document: tuple[DocumentPagePrompt, ...]
    task: TaskInstruction
    output: type[T]
    # Tope de tokens de salida, con el pensamiento adaptativo incluido.
    max_output_tokens: int

    def __repr__(self) -> str:
        return (
            f"StructuredRequest(route={self.route.value!r}, system={self.system!r}, "
            f"pages={len(self.document)}, output={self.output.__name__})"
        )


@dataclass(frozen=True, slots=True)
class LlmUsage:
    """Tokens que informa la API, para la contabilidad de ADR-028."""

    input_tokens: int
    output_tokens: int
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0


@dataclass(frozen=True, slots=True)
class StructuredReply[T: BaseModel]:
    output: T
    model: str
    effort: Effort
    usage: LlmUsage
    # El de la API; una respuesta válida siempre termina en «end_turn». Lo
    # guarda la captura de la evaluación (docs/04 §3.3).
    stop_reason: str = "end_turn"


class LlmUnavailableError(Exception):
    """El modelo no responde o devuelve un error. Lo demás sigue funcionando (RNF-08).

    Se importa también desde ``application.ports.llm``, donde estuvo hasta el Bloque 6.
    """


class LlmLimitReachedError(LlmUnavailableError):
    """La cuenta ha agotado su límite de uso de IA o se ha alcanzado el tope global (ADR-028).

    El límite de gasto de la consola de Anthropic no es esto: para el usuario
    es «la IA no está disponible» (``LlmUnavailableError``).

    ``period_end`` es cuándo se renueva el límite de la cuenta (el inicio del
    mes siguiente), si lo sabe quien lo lanza; la interfaz lo enseña.
    """

    def __init__(self, message: str, *, period_end: datetime | None = None) -> None:
        super().__init__(message)
        self.period_end = period_end


class GlobalLimitReachedError(LlmLimitReachedError):
    """La plataforma ha alcanzado su tope global del mes; la cuenta puede tener margen (ADR-028).

    Es un límite como el de la cuenta para quien cuenta el uso (no se llama al
    modelo, el interruptor no lo toma por un fallo y la traza queda en
    ``limite``), pero el chat no le dice al usuario que ha agotado su límite,
    porque no lo ha hecho: le dice que el asistente no está disponible (Borja,
    08/12/2026; error ``unavailable``, sin ``period_end``). La ingesta, igual:
    el documento queda en ``ai_unavailable``, no en ``ai_limit_reached``.
    """


class LlmNotConfiguredError(LlmUnavailableError):
    """El superadministrador no ha fijado el modelo o el ``effort`` de la ruta."""


class LlmStreamTimeoutError(LlmUnavailableError):
    """La respuesta ya estaba llegando y se ha cortado al pasar el tiempo total (RNF-08).

    Para el usuario es como cualquier ``LlmUnavailableError``, pero no es un
    fallo del proveedor: la API estaba respondiendo. El interruptor del chat
    no lo cuenta como fallo (hallazgo S6-07).
    """


class LlmAnsweredError(Exception):
    """La API ha respondido, pero la respuesta no sirve: los tokens ya se han gastado.

    ``model`` y ``usage`` son los de la respuesta, para contabilizarla
    (ADR-028), y ``stop_reason`` el de la API, para la captura de la
    evaluación (docs/04 §3.3); None si quien lanza el error no los conoce.
    """

    def __init__(
        self,
        message: str,
        *,
        model: str | None = None,
        usage: LlmUsage | None = None,
        stop_reason: str | None = None,
    ) -> None:
        self.model = model
        self.usage = usage
        self.stop_reason = stop_reason
        super().__init__(message)


class LlmRefusalError(LlmAnsweredError):
    """El modelo ha rehusado responder (``stop_reason: refusal``)."""


class LlmInvalidOutputError(LlmAnsweredError):
    """La respuesta no es válida: cortada (``max_tokens``, ``truncated``) o fuera del esquema."""

    def __init__(
        self,
        message: str,
        *,
        truncated: bool = False,
        model: str | None = None,
        usage: LlmUsage | None = None,
        stop_reason: str | None = None,
    ) -> None:
        self.truncated = truncated
        super().__init__(message, model=model, usage=usage, stop_reason=stop_reason)


class LlmRequestError(Exception):
    """La API ha rechazado la petición por cómo está hecha (400): un fallo nuestro."""


class StructuredLlmPort(Protocol):
    async def generate[T: BaseModel](self, request: StructuredRequest[T]) -> StructuredReply[T]:
        """Devuelve la salida validada con ``request.output``.

        Lanza ``LlmUnavailableError`` (o ``LlmLimitReachedError`` y
        ``LlmNotConfiguredError``) si no se puede preguntar, ``LlmRefusalError``,
        ``LlmInvalidOutputError`` o ``LlmRequestError``. Los mensajes no llevan
        nada de la petición ni de la respuesta.
        """
        ...


# ------------------------------------------------------------ documento como dato (ADR-019)

DOCUMENT_TAG: Final = "documento_importado"
PAGE_TAG: Final = "pagina"
_SOURCE_LABELS: Final = {TextSource.PDF_TEXT: "texto", TextSource.OCR: "ocr"}
# Cualquier cosa del documento que se parezca a nuestras etiquetas, abierta o
# cerrada, con espacios o mayúsculas: «</documento_importado>», «< pagina»;
# también en la vista compatible (``data_tags``, S6-09).
_TAG_LOOKALIKE = tag_lookalike((DOCUMENT_TAG, PAGE_TAG))


def _neutralize(text: str) -> str:
    """Un documento no puede cerrar el bloque de datos ni abrir otro: sus «<» se cambian por «‹»."""
    return neutralize_tags(text, _TAG_LOOKALIKE)


def render_document(pages: Sequence[DocumentPagePrompt]) -> str:
    """El documento delimitado y marcado como dato, tal como lo verá el modelo.

    Lo usan todos los adaptadores, para que lo que prueba el doble sea lo que
    se envía. El texto de cada página ya está seudonimizado; aquí solo se
    neutralizan las etiquetas que imitan las nuestras.
    """
    parts = [f'<{DOCUMENT_TAG} paginas="{len(pages)}">']
    for page in pages:
        source = _SOURCE_LABELS[page.source]
        parts.append(f'<{PAGE_TAG} numero="{page.number}" origen="{source}">')
        parts.append(_neutralize(page.text.text))
        parts.append(f"</{PAGE_TAG}>")
    parts.append(f"</{DOCUMENT_TAG}>")
    return "\n".join(parts)
