"""ClaudeStructuredLlm: ``StructuredLlmPort`` con la API de Claude (ADR-005, ADR-019, ADR-030).

Parámetros comprobados en la documentación oficial el 24/11/2026:

- **Salida estructurada** con ``output_config.format`` (``json_schema``), sin
  cabecera beta. Con ``claude-opus-5-6`` no se puede forzar una herramienta
  (``tool_choice`` ``any`` o ``tool`` devuelven 400), y la salida
  estructurada da el JSON sin herramientas. No se envía ``temperature``.
- **``effort`` explícito** en ``output_config.effort``, leído con el modelo de
  ``platform_settings`` (``AiSettingsPort``). No se envía ``thinking``: el
  pensamiento adaptativo está siempre activo y cuenta para ``max_tokens``.
- **Prompt caching** con ``cache_control`` en el prompt de sistema, que es el
  prefijo estable (ADR-028). El mínimo cacheable es de 512 tokens.
- **No se usa el fallback de modelo del servidor** (``fallbacks``): el modelo
  solo lo elige el superadministrador (RF-SA-02).
- **``stop_reason``** se comprueba antes de leer: ``refusal`` y
  ``max_tokens`` (o ``model_context_window_exceeded``) son errores tipados.
  Cualquier otro que no sea ``end_turn``, como ``schema_enforcement_failed``
  de ``claude-opus-5-6``, es una respuesta no válida.
  La respuesta puede empezar con bloques ``thinking``: se lee el texto por
  tipo de bloque, no por posición.

Errores: 429 y 5xx, conexión, tiempo agotado, clave rechazada y límite de
gasto de la consola de Anthropic → ``LlmUnavailableError`` (el SDK ya
reintenta dos veces con espera los 408, 409, 429 y 5xx); 400 →
``LlmRequestError``. El límite de la cuenta (ADR-028) no es de este adaptador.
Ningún mensaje ni log lleva nada de la petición ni de la respuesta: solo la
ruta, el modelo, los tokens, el tipo de error, el código HTTP y el
``request-id``.

La clave de la API solo existe en el servidor y solo la recibe este adaptador.
"""

import time
from typing import TYPE_CHECKING, Final

import anthropic
import structlog
from pydantic import BaseModel, SecretStr, ValidationError

from kapataz.application.interpretation.schemas import output_json_schema
from kapataz.application.ports.llm import LlmUnavailableError
from kapataz.application.ports.structured_llm import (
    AiSettingsPort,
    LlmInvalidOutputError,
    LlmNotConfiguredError,
    LlmRefusalError,
    LlmRequestError,
    LlmUsage,
    StructuredReply,
    StructuredRequest,
    render_document,
)

if TYPE_CHECKING:
    from anthropic.types import MessageParam, TextBlockParam

_log = structlog.get_logger(__name__)

# Tiempo de una petición, sin contar los reintentos del SDK. RNF-05 pide menos
# de 30 s por página en toda la ingesta; esto es el techo para no colgar el
# worker si la API no contesta.
DEFAULT_TIMEOUT_SECONDS: Final = 90.0
DEFAULT_MAX_RETRIES: Final = 2
_TRUNCATED: Final = frozenset({"max_tokens", "model_context_window_exceeded"})


class ClaudeStructuredLlm:
    def __init__(
        self,
        api_key: SecretStr,
        settings: AiSettingsPort,
        *,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        client: anthropic.AsyncAnthropic | None = None,
    ) -> None:
        self._settings = settings
        self._client = client or anthropic.AsyncAnthropic(
            api_key=api_key.get_secret_value(),
            timeout=timeout_seconds,
            max_retries=max_retries,
        )

    def __repr__(self) -> str:
        return "ClaudeStructuredLlm()"

    async def generate[T: BaseModel](self, request: StructuredRequest[T]) -> StructuredReply[T]:
        settings = await self._settings.for_route(request.route)
        if settings is None:
            _log.warning("llm_sin_configurar", ruta=request.route.value)
            msg = "El superadministrador no ha fijado el modelo de esta ruta."
            raise LlmNotConfiguredError(msg)
        system: list[TextBlockParam] = [
            {"type": "text", "text": request.system.text, "cache_control": {"type": "ephemeral"}}
        ]
        messages: list[MessageParam] = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": render_document(request.document)},
                    {"type": "text", "text": request.task.text},
                ],
            }
        ]
        started = time.monotonic()
        try:
            response = await self._client.messages.create(
                model=settings.model,
                max_tokens=request.max_output_tokens,
                system=system,
                messages=messages,
                output_config={
                    "effort": settings.effort.value,
                    "format": {"type": "json_schema", "schema": output_json_schema(request.output)},
                },
            )
        except anthropic.APIError as error:
            raise _translated(error, request.route.value, settings.model) from None
        elapsed_ms = round((time.monotonic() - started) * 1000)
        usage = LlmUsage(
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            cache_creation_input_tokens=response.usage.cache_creation_input_tokens or 0,
            cache_read_input_tokens=response.usage.cache_read_input_tokens or 0,
        )
        _log.info(
            "llm_peticion",
            ruta=request.route.value,
            modelo=response.model,
            effort=settings.effort.value,
            prompt=f"{request.system.name}/{request.system.version}",
            stop_reason=response.stop_reason,
            tokens_entrada=usage.input_tokens,
            tokens_salida=usage.output_tokens,
            tokens_cache_escritura=usage.cache_creation_input_tokens,
            tokens_cache_lectura=usage.cache_read_input_tokens,
            duracion_ms=elapsed_ms,
        )
        # Con la respuesta en la mano, los tokens ya se han gastado: los errores
        # los llevan para contabilizarlos (ADR-028).
        if response.stop_reason == "refusal":
            msg = "El modelo ha rehusado responder."
            raise LlmRefusalError(
                msg, model=response.model, usage=usage, stop_reason=response.stop_reason
            )
        if response.stop_reason in _TRUNCATED:
            msg = "La respuesta del modelo se ha cortado."
            raise LlmInvalidOutputError(
                msg,
                truncated=True,
                model=response.model,
                usage=usage,
                stop_reason=response.stop_reason,
            )
        if response.stop_reason != "end_turn":
            msg = "El modelo no ha terminado su respuesta."
            raise LlmInvalidOutputError(
                msg, model=response.model, usage=usage, stop_reason=response.stop_reason
            )
        text = "".join(block.text for block in response.content if block.type == "text")
        try:
            output = request.output.model_validate_json(text)
        except ValidationError:
            # El error de Pydantic lleva el valor recibido: no se encadena ni se registra.
            msg = "La respuesta del modelo no sigue el esquema."
            raise LlmInvalidOutputError(
                msg, model=response.model, usage=usage, stop_reason=response.stop_reason
            ) from None
        return StructuredReply(
            output=output,
            model=response.model,
            effort=settings.effort,
            usage=usage,
            stop_reason=response.stop_reason,
        )


def _translated(error: anthropic.APIError, route: str, model: str) -> Exception:
    status = getattr(error, "status_code", None)
    _log.warning(
        "llm_error",
        ruta=route,
        modelo=model,
        tipo=type(error).__name__,
        estado=status,
        request_id=getattr(error, "request_id", None),
    )
    if isinstance(error, anthropic.BadRequestError):
        return LlmRequestError("La API ha rechazado la petición.")
    return LlmUnavailableError("La API de Claude no está disponible.")
