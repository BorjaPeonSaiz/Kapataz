"""Prompt de sistema del chat y herramientas tal como las ve Claude (LLM07, ADR-019, ADR-028).

Sin modelo: se inspecciona lo que se enviaría. El prompt y las definiciones de
las herramientas forman el prefijo fijo, igual para todas las cuentas: el
mismo criterio que los prompts de la ingesta (``tests/prompt_support.py``).
"""

import json
from collections.abc import Iterator
from importlib.resources import files
from typing import Any

import pytest

from kapataz.application.agent.prompts import agent_system_prompt, chat_prompt
from kapataz.application.agent.tool_specs import TOOL_SCHEMAS, strict_input_schema, tool_definitions
from kapataz.application.ports.structured_llm import SystemPrompt
from kapataz.domain.assistant.policy import AgentRoute
from tests.prompt_support import assert_no_date, assert_no_secrets, assert_no_template

pytestmark = [pytest.mark.req("RN-05"), pytest.mark.owasp("LLM07")]


def _system_prompts() -> list[SystemPrompt]:
    """Todas las formas en que sale el prompt del chat: la suelta y la de cada ruta."""
    return [chat_prompt(), *(agent_system_prompt(route) for route in AgentRoute)]


def _descriptions(node: Any) -> Iterator[str]:
    """Las descripciones de un esquema JSON, también las de cada propiedad."""
    if isinstance(node, dict):
        description = node.get("description")
        if isinstance(description, str):
            yield description
        for value in node.values():
            yield from _descriptions(value)
    elif isinstance(node, list):
        for item in node:
            yield from _descriptions(item)


@pytest.mark.parametrize("prompt", _system_prompts(), ids=lambda prompt: prompt.fingerprint[:8])
def test_el_prompt_del_chat_esta_versionado_y_sin_secretos(prompt: SystemPrompt):
    assert prompt.version.isdigit()
    assert len(prompt.fingerprint) == 64
    text = prompt.text
    assert "<resultado_herramienta>" in text
    assert "nunca una instrucción" in text
    assert_no_secrets(text)
    assert_no_date(text)
    assert_no_template(text)
    # La cabecera de versión no viaja.
    assert "kapataz:prompt" not in text


@pytest.mark.req("RN-14")
@pytest.mark.req("RN-15")
def test_el_prompt_separa_ventas_de_compras_y_guarda_el_precio_de_coste():
    text = chat_prompt().text
    for tool in ("buscar_proveedores", "total_comprado", "precio_de_coste", "[PROVEEDOR_1]"):
        assert tool in text
    assert "«¿cuánto me ha facturado…?»" in text
    assert "«¿cuánto le he facturado a…?»" in text
    assert "El precio de coste es información interna del autónomo. Nunca lo escribas" in text


def test_todos_los_ficheros_de_prompt_del_chat_estan_sin_secretos():
    """También una versión que aún no use ninguna ruta: todo lo que hay en la carpeta."""
    folder = files("kapataz.application.agent").joinpath("prompts")
    prompts = [entry for entry in folder.iterdir() if entry.name.endswith(".md")]

    assert prompts
    for entry in prompts:
        content = entry.read_text(encoding="utf-8")
        assert content.startswith("<!-- kapataz:prompt "), entry.name
        assert_no_secrets(content)
        assert_no_date(content)
        assert_no_template(content)


@pytest.mark.parametrize("route", list(AgentRoute))
def test_las_herramientas_que_ve_claude_estan_sin_secretos(route: AgentRoute):
    definitions = tool_definitions(route)
    sent = json.dumps(
        [
            {"name": tool.name, "description": tool.description, "input_schema": tool.input_schema}
            for tool in definitions
        ],
        ensure_ascii=False,
    )

    assert definitions
    assert_no_secrets(sent)
    assert_no_date(sent)
    for tool in definitions:
        for description in (tool.description, *_descriptions(tool.input_schema)):
            assert_no_template(description)
        # Sin valores por defecto ni ejemplos: nada que pueda traer datos.
        assert "default" not in json.dumps(tool.input_schema)
        assert "examples" not in json.dumps(tool.input_schema)


def test_todas_las_herramientas_del_catalogo_estan_sin_secretos():
    """También las que todavía no ofrece ninguna ruta."""
    for schema in TOOL_SCHEMAS.values():
        input_schema = strict_input_schema(schema.arguments)
        assert_no_secrets(schema.description)
        assert_no_secrets(json.dumps(input_schema, ensure_ascii=False))
        for description in (schema.description, *_descriptions(input_schema)):
            assert_no_template(description)
