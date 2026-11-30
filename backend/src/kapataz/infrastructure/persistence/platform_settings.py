"""SqlAiSettings: el modelo de Claude y el ``effort`` de cada ruta, de ``platform_settings``.

RF-SA-02, ADR-005 y migración 0007.

``platform_settings`` es una tabla global (lista cerrada de ADR-024) de una
sola fila que el rol de la app solo puede leer. Este adaptador es lo único
que la consulta, y solo lee las columnas de la IA. Se lee en cada petición:
el cambio del superadministrador vale desde la siguiente, sin reiniciar.
"""

from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from kapataz.application.ports.structured_llm import AiRouteSettings, Effort, LlmRoute

# Una consulta literal por ruta: ninguna parte del SQL se construye en tiempo de ejecución.
_QUERIES: Final = {
    LlmRoute.CHAT: text("SELECT claude_model, effort_chat FROM platform_settings WHERE id = 1"),
    LlmRoute.CLASSIFICATION: text(
        "SELECT claude_model, effort_classification FROM platform_settings WHERE id = 1"
    ),
    LlmRoute.EXTRACTION: text(
        "SELECT claude_model, effort_extraction FROM platform_settings WHERE id = 1"
    ),
}


class SqlAiSettings:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def for_route(self, route: LlmRoute) -> AiRouteSettings | None:
        async with self._engine.connect() as connection:
            row = (await connection.execute(_QUERIES[route])).first()
        if row is None:
            return None
        model, effort = row
        if model is None or effort is None:
            return None
        return AiRouteSettings(model=model, effort=Effort(effort))
