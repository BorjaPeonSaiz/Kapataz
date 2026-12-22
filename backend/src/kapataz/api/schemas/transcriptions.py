"""Esquemas de /api/transcriptions (``docs/09-diseno-voz.md`` §2).

Propios de la API: no exponen la entidad del dominio. ``cancelled`` no sale
nunca: una transcripción cancelada responde 404. Los literales los compara con
el dominio ``tests/contract/test_literales_de_la_voz.py``.
"""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

TranscriptionStatusValue = Literal["queued", "running", "done", "failed"]
TranscriptionFailureValue = Literal["no-se-ha-entendido", "fallo-de-transcripcion"]


class TranscriptionOut(BaseModel):
    """Estado de una transcripción. El texto o el motivo se entregan una sola vez."""

    id: UUID
    status: TranscriptionStatusValue
    text: str | None = Field(
        default=None,
        description=(
            "Solo con `done`: lo transcrito, para añadirlo a la caja del chat. Después la "
            "transcripción responde 404."
        ),
    )
    code: TranscriptionFailureValue | None = Field(
        default=None, description="Solo con `failed`: por qué no hay texto."
    )
