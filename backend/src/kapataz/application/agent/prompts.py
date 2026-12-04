"""Prompt de sistema del chat, leído de su fichero versionado (ADR-019, docs/04 §3.6).

El fichero empieza con ``<!-- kapataz:prompt <nombre> <versión> -->``. Cambiar
el texto exige subir la versión, y la huella cambia sola. El prompt no lleva
datos de ninguna cuenta ni secretos (LLM07): con las herramientas forma el
prefijo estable que se guarda en caché, igual para todas las cuentas (ADR-028).

La versión 1 es la de la fase 2.0 del Bloque 6, sin herramientas. El bucle del
agente (fase 2.1) la sustituye y añade a la huella las definiciones de las
herramientas.
"""

import hashlib
import re
from functools import cache
from importlib.resources import files
from typing import Final

from kapataz.application.ports.structured_llm import SystemPrompt

_HEADER: Final = re.compile(r"\A<!-- kapataz:prompt (?P<name>[a-z_]+) (?P<version>[0-9]+) -->\n")
CHAT_PROMPT_NAME: Final = "chat"


class ChatPromptFileError(Exception):
    """El fichero del prompt no tiene el formato esperado: es un fallo de despliegue."""


@cache
def chat_prompt() -> SystemPrompt:
    raw = files("kapataz.application.agent").joinpath("prompts", f"{CHAT_PROMPT_NAME}.md")
    content = raw.read_text(encoding="utf-8").replace("\r\n", "\n")
    header = _HEADER.match(content)
    if header is None or header["name"] != CHAT_PROMPT_NAME:
        msg = "El prompt del chat no empieza con su cabecera de versión."
        raise ChatPromptFileError(msg)
    text = content[header.end() :].strip()
    if not text:
        msg = "El prompt del chat está vacío."
        raise ChatPromptFileError(msg)
    return SystemPrompt(
        name=CHAT_PROMPT_NAME,
        version=header["version"],
        text=text,
        fingerprint=hashlib.sha256(content.encode()).hexdigest(),
    )
