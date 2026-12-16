"""Prompt de sistema del chat, leído de su fichero versionado (ADR-019, docs/04 §3.6).

El fichero empieza con ``<!-- kapataz:prompt <nombre> <versión> -->``. Cambiar
el texto exige subir la versión, y la huella cambia sola. El prompt no lleva
datos de ninguna cuenta ni secretos (LLM07): con las herramientas forma el
prefijo estable que se guarda en caché, igual para todas las cuentas (ADR-028).

Versión 2 (fase 2.1 del Bloque 6): el bucle del agente con herramientas de
lectura, marcadores de cifras y referencias cortas. Versión 3 (fase 2.5 del
Bloque 7): preparar presupuestos que confirma el usuario. La huella del agente
(``agent_system_prompt``) cubre el fichero y las definiciones de las
herramientas de la ruta: cambiar una descripción o un esquema cambia la huella
que se guarda en ``agent_runs.prompt_hash``.
"""

import hashlib
import json
import re
from functools import cache
from importlib.resources import files
from typing import Final

from kapataz.application.agent.tool_specs import tool_definitions
from kapataz.application.ports.structured_llm import SystemPrompt
from kapataz.domain.assistant.policy import AgentRoute

_HEADER: Final = re.compile(r"\A<!-- kapataz:prompt (?P<name>[a-z_]+) (?P<version>[0-9]+) -->\n")
CHAT_PROMPT_NAME: Final = "chat"


class ChatPromptFileError(Exception):
    """El fichero del prompt no tiene el formato esperado: es un fallo de despliegue."""


@cache
def _chat_file() -> tuple[str, str, str]:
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
    return header["version"], text, content


@cache
def chat_prompt() -> SystemPrompt:
    """El prompt del chat; su huella es la del fichero."""
    version, text, content = _chat_file()
    return SystemPrompt(
        name=CHAT_PROMPT_NAME,
        version=version,
        text=text,
        fingerprint=hashlib.sha256(content.encode()).hexdigest(),
    )


@cache
def agent_system_prompt(route: AgentRoute) -> SystemPrompt:
    """El prompt del agente en ``route``; su huella cubre también las herramientas de la ruta."""
    version, text, content = _chat_file()
    tools = [
        {"name": tool.name, "description": tool.description, "input_schema": tool.input_schema}
        for tool in tool_definitions(route)
    ]
    canonical = json.dumps(tools, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return SystemPrompt(
        name=CHAT_PROMPT_NAME,
        version=version,
        text=text,
        fingerprint=hashlib.sha256((content + "\n" + canonical).encode()).hexdigest(),
    )
