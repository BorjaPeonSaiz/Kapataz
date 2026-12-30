"""Aviso de IA: el usuario sabe cómo se usa la IA antes de usarla (RNF-01, S6-13, ``docs/11`` §4.1).

El texto lo pone la SPA (``i18n/settings.ts``) y aquí vive su versión. Al
cambiar el texto se cambia la versión en tres sitios: aquí, en
``api/schemas/auth.py`` (``AiNoticeVersionValue``) y en ``stores/aiNotice.ts``.
El contrato la publica como literal, así que la SPA no compila con otra, y una
prueba suya guarda la huella del texto de cada versión. Quien aceptó una
versión anterior vuelve a verlo.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Final

# Fecha del texto vigente.
AI_NOTICE_VERSION: Final = "2026-12-30"


@dataclass(frozen=True, slots=True)
class AiNoticeAcceptance:
    """Qué versión del aviso aceptó el usuario y cuándo."""

    version: str
    accepted_at: datetime

    @property
    def is_current(self) -> bool:
        return self.version == AI_NOTICE_VERSION
