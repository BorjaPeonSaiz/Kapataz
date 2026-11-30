"""StaticAiSettings: ajustes de IA fijos para pruebas y el harness de evaluación (ADR-008).

Es el gemelo de ``SqlAiSettings``. No lo conecta ``bootstrap``: en producción
el modelo solo sale de ``platform_settings``. Quien lo construye le pasa el
modelo; nada aquí lo fija.
"""

from collections.abc import Mapping

from kapataz.application.ports.structured_llm import AiRouteSettings, LlmRoute


class StaticAiSettings:
    def __init__(self, routes: Mapping[LlmRoute, AiRouteSettings] | None = None) -> None:
        self._routes = dict(routes or {})
        self.reads: list[LlmRoute] = []

    async def for_route(self, route: LlmRoute) -> AiRouteSettings | None:
        self.reads.append(route)
        return self._routes.get(route)
