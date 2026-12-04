"""LlmPort solo acepta texto seudonimizado y bloques del propio modelo (RN-11, ADR-030).

Cada ``# type: ignore[arg-type]`` es también una prueba: mypy corre con
``warn_unused_ignores`` (strict), así que si el puerto dejara de rechazar un
``str`` en tiempo de comprobación de tipos, el ignore sobraría y el CI fallaría.
"""

import copy
import pickle

import pytest

from kapataz.application.ports.llm import (
    AgentStep,
    ChatRequest,
    ChatTurn,
    ModelTurn,
    ToolDefinition,
    ToolResult,
)
from kapataz.application.ports.model_turn import mint_model_turn
from kapataz.application.ports.structured_llm import LlmRoute
from tests.chat_support import SEARCH_TOOL, chat_request, sanitized

pytestmark = pytest.mark.req("RN-11")

CLEAR = "Presupuesto para Marta Quiroga, Calle Mayor 1"


def _turn(*call_ids: str) -> ModelTurn:
    return mint_model_turn([], producer="fake", model="fake-llm", tool_call_ids=call_ids)


@pytest.mark.owasp("LLM02")
def test_el_puerto_rechaza_texto_sin_seudonimizar():
    base = chat_request("hola")
    with pytest.raises(TypeError, match="seudonimizado"):
        ChatRequest(
            route=LlmRoute.CHAT,
            system=base.system,
            tools=(),
            history=(),
            message=CLEAR,  # type: ignore[arg-type]
            max_output_tokens=100,
        )
    with pytest.raises(TypeError, match="seudonimizado"):
        ChatTurn(role="user", text=CLEAR)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="seudonimizado"):
        ToolResult(call_id="toolu_1", content=CLEAR)  # type: ignore[arg-type]


def test_los_bloques_del_modelo_solo_los_crea_el_adaptador():
    with pytest.raises(TypeError, match="adaptador"):
        ModelTurn("[]", producer="fake", model="x", tool_call_ids=())
    with pytest.raises(TypeError, match="adaptador"):
        ModelTurn("[]", producer="fake", model="x", tool_call_ids=(), _key=object())
    with pytest.raises(TypeError, match="subclases"):
        type("Otro", (ModelTurn,), {})
    turn = _turn("toolu_1")
    for clone in (copy.copy, copy.deepcopy, pickle.dumps):
        with pytest.raises(TypeError):
            clone(turn)
    with pytest.raises(TypeError, match="adaptador"):
        AgentStep(model_turn="[]", results=())  # type: ignore[arg-type]


def test_cada_llamada_tiene_exactamente_un_resultado():
    result = ToolResult("toolu_1", sanitized("ok"))
    AgentStep(_turn("toolu_1"), (result,))
    for turn, results in [
        (_turn("toolu_1"), ()),
        (_turn("toolu_1", "toolu_2"), (result,)),
        (_turn("toolu_1"), (result, result)),
        (_turn("toolu_2"), (result,)),
        (_turn(), ()),
    ]:
        with pytest.raises(ValueError, match="resultado"):
            AgentStep(turn, results)


@pytest.mark.owasp("LLM07")
def test_las_herramientas_son_objetos_cerrados_con_nombre_valido():
    schema = dict(SEARCH_TOOL.input_schema)
    with pytest.raises(ValueError, match="nombre"):
        ToolDefinition("buscar clientes", "Busca.", schema)
    with pytest.raises(ValueError, match="descripción"):
        ToolDefinition("buscar_clientes", " ", schema)
    with pytest.raises(ValueError, match="additionalProperties"):
        ToolDefinition("buscar_clientes", "Busca.", {**schema, "additionalProperties": True})
    with pytest.raises(ValueError, match="mismo nombre"):
        chat_request("h", tools=[SEARCH_TOOL, SEARCH_TOOL])


def test_la_peticion_valida_mensaje_historial_y_tope():
    with pytest.raises(ValueError, match="vacío"):
        chat_request("   ")
    with pytest.raises(ValueError, match="historial"):
        chat_request("h", history=[("assistant", "hola")])
    with pytest.raises(ValueError, match="tope"):
        chat_request("h", max_output_tokens=0)
