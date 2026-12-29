"""Dobles y peticiones para las pruebas del uso de IA (ADR-028).

``CountingLlm`` envuelve ``FakeStructuredLlm`` (la factura que cuadra de
``interpretation_support``) y responde con los tokens que diga cada prueba,
para comprobar la contabilidad con números exactos. Puede esperar antes de
responder, para que dos tareas coincidan en el tiempo.
"""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime

from pydantic import BaseModel

from kapataz.application.ai_usage.metering import AiUsageMeter, AiUsagePolicy, reserved_tokens
from kapataz.application.interpretation.prompts import classification_prompt, classification_task
from kapataz.application.interpretation.schemas import ClassificationOutput
from kapataz.application.ports.structured_llm import (
    AiRouteSettings,
    DocumentPagePrompt,
    Effort,
    LlmRoute,
    LlmUsage,
    StructuredReply,
    StructuredRequest,
)
from kapataz.domain.ai_usage.model import AiLimits, MonthlyTokenLimit
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.llm.fake_structured import FakeStructuredLlm
from kapataz.infrastructure.llm.static_ai_settings import StaticAiSettings
from tests.interpretation_support import classification_output, extraction_output

# Un martes de noviembre a media mañana en Madrid.
NOW = datetime(2026, 11, 24, 10, 0, tzinfo=UTC)
USAGE = LlmUsage(
    input_tokens=1_200,
    output_tokens=300,
    cache_creation_input_tokens=40,
    cache_read_input_tokens=60,
)
MAX_OUTPUT_TOKENS = 4_000


def classification_request(
    max_output_tokens: int = MAX_OUTPUT_TOKENS,
    document: tuple[DocumentPagePrompt, ...] = (),
) -> StructuredRequest[ClassificationOutput]:
    return StructuredRequest(
        route=LlmRoute.CLASSIFICATION,
        system=classification_prompt().system,
        document=document,
        task=classification_task(),
        output=ClassificationOutput,
        max_output_tokens=max_output_tokens,
    )


# Lo que reserva ``classification_request()``: su entrada estimada y su tope de salida.
RESERVED_TOKENS = reserved_tokens(classification_request())


class CountingLlm:
    """``StructuredLlmPort`` de prueba: la respuesta del guion con los tokens ``usage``."""

    def __init__(
        self,
        *errors: Exception,
        usage: LlmUsage = USAGE,
        delay_seconds: float = 0.0,
    ) -> None:
        self.inner = FakeStructuredLlm(responder=self._respond)
        self._errors = list(errors)
        self._usage = usage
        self._delay = delay_seconds

    @property
    def requests(self) -> list[StructuredRequest[BaseModel]]:
        return self.inner.requests

    def _respond(self, request: StructuredRequest[BaseModel]) -> BaseModel | Exception:
        if self._errors:
            return self._errors.pop(0)
        if request.route is LlmRoute.EXTRACTION:
            return extraction_output()
        return classification_output()

    async def generate[T: BaseModel](self, request: StructuredRequest[T]) -> StructuredReply[T]:
        if self._delay:
            await asyncio.sleep(self._delay)
        reply = await self.inner.generate(request)
        return replace(reply, usage=self._usage)


def configured() -> StaticAiSettings:
    """Todas las rutas configuradas, con un modelo de mentira: el doble no lo usa."""
    return StaticAiSettings(
        {route: AiRouteSettings(model="modelo-de-prueba", effort=Effort.LOW) for route in LlmRoute}
    )


def meter(
    factory,
    limit: int = 100_000,
    *,
    at: datetime = NOW,
    settings: StaticAiSettings | None = None,
    global_limit: int | None = None,
) -> AiUsageMeter:
    return AiUsageMeter(
        factory,
        FrozenClock(at),
        policy(limit, global_limit=global_limit),
        configured() if settings is None else settings,
    )


def policy(limit: int = 100_000, *, global_limit: int | None = None) -> AiUsagePolicy:
    return AiUsagePolicy(
        AiLimits(
            account=MonthlyTokenLimit(limit),
            platform=None if global_limit is None else MonthlyTokenLimit(global_limit),
        )
    )
