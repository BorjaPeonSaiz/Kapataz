"""La lista de modelos de la API de Claude (ADR-005, «Último Opus, con aviso»).

Consultarla no gasta tokens. La usa el worker una vez al día, y solo para
avisar: el modelo lo sigue cambiando el superadministrador.
"""

from typing import Final

import anthropic
import structlog
from pydantic import SecretStr

from kapataz.application.ports.platform import PublishedModel

_TIMEOUT_SECONDS: Final = 30.0
# La línea la dice la API: no se deduce del nombre.
_LINE: Final = "opus"
# La API da la fecha epoch cuando no sabe la de publicación.
_FIRST_YEAR: Final = 2023

_log = structlog.get_logger(__name__)


class ClaudeModelCatalog:
    def __init__(
        self, api_key: SecretStr, *, client: anthropic.AsyncAnthropic | None = None
    ) -> None:
        self._client = client or anthropic.AsyncAnthropic(
            api_key=api_key.get_secret_value(), timeout=_TIMEOUT_SECONDS
        )

    def __repr__(self) -> str:
        return "ClaudeModelCatalog()"

    async def newest_opus(self) -> PublishedModel | None:
        found = [
            PublishedModel(model.id, model.created_at)
            async for model in self._client.models.list(lifecycle=["active"])
            if model.line == _LINE
        ]
        for model in found:
            if model.released_at.year < _FIRST_YEAR:
                # No se puede comparar: podría ser el nuevo, y el aviso callaría.
                _log.warning("opus_sin_fecha_de_publicacion", modelo=model.name)
        return max(found, key=lambda model: model.released_at, default=None)
