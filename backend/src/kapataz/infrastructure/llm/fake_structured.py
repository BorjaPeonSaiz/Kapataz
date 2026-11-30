"""FakeStructuredLlm: el gemelo determinista de ``ClaudeStructuredLlm`` para CI (ADR-008).

Responde lo que diga el guion de cada prueba: una salida (que se serializa y
se vuelve a validar con el esquema de la petición, como haría la API) o un
error. ``requests`` guarda cada petición y ``sent`` el texto exacto que
habría salido hacia Claude (documento delimitado y tarea), para las pruebas de
fuga (RNF-17) y de delimitación (RN-05).
"""

from collections import deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from pydantic import BaseModel

from kapataz.application.ports.structured_llm import (
    AiRouteSettings,
    Effort,
    LlmRoute,
    LlmUsage,
    StructuredReply,
    StructuredRequest,
    render_document,
)

type Scripted = BaseModel | Exception
type Responder = Callable[[StructuredRequest[BaseModel]], Scripted]

FAKE_SETTINGS = AiRouteSettings(model="fake-llm", effort=Effort.MEDIUM)


@dataclass(frozen=True, slots=True)
class SentRequest:
    """Lo que el adaptador real enviaría: sistema, documento delimitado y tarea."""

    route: LlmRoute
    system: str
    user: tuple[str, str]

    @property
    def text(self) -> str:
        return "\n".join((self.system, *self.user))


class FakeStructuredLlm:
    def __init__(
        self,
        script: Mapping[LlmRoute, Iterable[Scripted]] | None = None,
        *,
        responder: Responder | None = None,
    ) -> None:
        self._script = {route: deque(items) for route, items in (script or {}).items()}
        self._responder = responder
        self.requests: list[StructuredRequest[BaseModel]] = []
        self.sent: list[SentRequest] = []

    async def generate[T: BaseModel](self, request: StructuredRequest[T]) -> StructuredReply[T]:
        self.requests.append(request)
        self.sent.append(
            SentRequest(
                route=request.route,
                system=request.system.text,
                user=(render_document(request.document), request.task.text),
            )
        )
        scripted = self._next(request)
        if isinstance(scripted, Exception):
            raise scripted
        # Como la API: la salida viaja en JSON y se valida con el esquema pedido.
        output = request.output.model_validate_json(scripted.model_dump_json(by_alias=True))
        usage = LlmUsage(input_tokens=len(self.sent[-1].text) // 4, output_tokens=0)
        return StructuredReply(
            output=output, model=FAKE_SETTINGS.model, effort=FAKE_SETTINGS.effort, usage=usage
        )

    def _next(self, request: StructuredRequest[BaseModel]) -> Scripted:
        queue = self._script.get(request.route)
        if queue:
            return queue.popleft()
        if self._responder is not None:
            return self._responder(request)
        msg = f"FakeStructuredLlm: no hay respuesta preparada para la ruta {request.route.value}."
        raise AssertionError(msg)
