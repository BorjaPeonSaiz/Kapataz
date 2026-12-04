"""ConversationRetention: borra lo que pasa del plazo de las conversaciones (90 días).

Decisión de Borja del 04/12/2026 (Bloque 6, ADR-030, «Precisiones»): el texto
real del chat se guarda 90 días. Trabaja en la cuenta fijada en la unidad de
trabajo (ADR-024): el código filtra por ella y RLS lo vuelve a hacer. Solo
devuelve cuántas filas ha borrado, nunca su contenido.
"""

from datetime import datetime
from typing import Protocol


class ConversationRetention(Protocol):
    async def delete_messages_before(self, cutoff: datetime) -> int:
        """Borra los mensajes escritos antes de ``cutoff``; devuelve cuántos."""
        ...

    async def delete_conversations_inactive_since(self, cutoff: datetime) -> int:
        """Borra las conversaciones sin mensajes desde antes de ``cutoff``; devuelve cuántas.

        Sus propuestas caen en cascada; sus trazas (``agent_runs``) se quedan
        sin la conversación, como al borrarla el usuario (migración 0017).
        """
        ...
