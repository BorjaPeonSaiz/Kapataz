"""Catálogo de herramientas y lista blanca del turno (§4.6, ADR-018, ADR-019)."""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.domain.assistant.errors import InvalidToolPolicyError
from kapataz.domain.assistant.policy import (
    ROUTE_TOOLS,
    AgentRoute,
    ToolDecision,
    TurnToolPolicy,
    offered_tools,
)
from kapataz.domain.assistant.tools import (
    TOOL_CATALOG,
    TRACEABLE_STRING,
    UNKNOWN_TOOL,
    ToolKind,
    ToolName,
    ToolSpec,
    find_tool,
    traced_arguments,
    traced_tool_name,
)

READ_TOOLS = tuple(name for name, spec in TOOL_CATALOG.items() if spec.kind is ToolKind.READ)
WRITE_TOOLS = tuple(name for name, spec in TOOL_CATALOG.items() if spec.kind is ToolKind.WRITE)
ALL_TOOLS = tuple(ToolName)


def _policy_with_everything(*, permitted: frozenset[ToolName] | None = None) -> TurnToolPolicy:
    """Una ruta hipotética que ofrece todas las herramientas, también las de escritura."""
    return TurnToolPolicy(
        offered=ALL_TOOLS, permitted=frozenset(ALL_TOOLS) if permitted is None else permitted
    )


# ------------------------------------------------------------------ catálogo


@pytest.mark.req("RF-CO-01")
@pytest.mark.req("RF-CO-04")
@pytest.mark.req("RF-CM-03")
@pytest.mark.req("RF-CM-04")
def test_el_catalogo_tiene_las_quince_herramientas_de_la_v1():
    assert set(TOOL_CATALOG) == set(ToolName)
    assert len(READ_TOOLS) == 11
    assert {"buscar_proveedores", "total_comprado", "precio_de_coste"} <= set(READ_TOOLS)
    assert set(WRITE_TOOLS) == {
        ToolName.PROPOSE_QUOTE,
        ToolName.PROPOSE_INVOICE,
        ToolName.PROPOSE_PAYMENT,
        ToolName.PROPOSE_CORRECTIVE_INVOICE,
    }
    assert ToolName.SEARCH_SIMILAR_WORK.value == "buscar_trabajos_similares"


@pytest.mark.req("RN-04")
@pytest.mark.owasp("LLM06")
def test_llm06_ninguna_herramienta_escribe_directamente():
    """Toda herramienta de escritura pide confirmación y, en cualquier turno, solo se propone."""
    policy = _policy_with_everything()
    for name, spec in TOOL_CATALOG.items():
        decision = policy.decide(name.value)
        if spec.kind is ToolKind.WRITE:
            assert spec.requires_confirmation, name
            assert decision is ToolDecision.PROPOSE, name
        else:
            assert not spec.requires_confirmation, name
            assert decision is ToolDecision.EXECUTE, name
    assert ToolDecision.EXECUTE not in {policy.decide(name.value) for name in WRITE_TOOLS}


@pytest.mark.req("RN-04")
def test_una_herramienta_de_escritura_se_llama_proponer():
    with pytest.raises(ValueError, match="no se llama como su clase"):
        ToolSpec(ToolName.PROPOSE_QUOTE, ToolKind.READ)
    with pytest.raises(ValueError, match="no se llama como su clase"):
        ToolSpec(ToolName.LIST_INVOICES, ToolKind.WRITE)


@pytest.mark.req("RF-CO-01")
@pytest.mark.parametrize("name", ["borrar_facturas", "BUSCAR_CLIENTES", "", "buscar_clientes "])
def test_un_nombre_que_no_esta_en_el_catalogo_no_es_ninguna_herramienta(name):
    assert find_tool(name) is None


@pytest.mark.req("RF-CO-07")
@pytest.mark.owasp("LLM02")
@pytest.mark.parametrize("requested", ["marta_lopez_garcia", "borrar todo", "Proponer_cobro"])
def test_llm02_la_traza_no_guarda_el_nombre_que_invento_el_modelo(requested):
    assert traced_tool_name(requested) == UNKNOWN_TOOL == "desconocida"
    assert traced_tool_name("proponer_cobro") == "proponer_cobro"


# --------------------------------------------------------- lista por ruta


@pytest.mark.req("RN-04")
@pytest.mark.req("RN-05")
def test_el_chat_ofrece_las_consultas_y_las_cuatro_escrituras():
    offered = offered_tools(AgentRoute.CHAT)
    writes = [spec.name for spec in offered if spec.kind is ToolKind.WRITE]
    assert {spec.name for spec in offered} == {*READ_TOOLS, *WRITE_TOOLS}
    # Las del Bloque 8, detrás de la del 7: el prefijo de la caché cambia una vez.
    assert writes == [
        ToolName.PROPOSE_QUOTE,
        ToolName.PROPOSE_INVOICE,
        ToolName.PROPOSE_PAYMENT,
        ToolName.PROPOSE_CORRECTIVE_INVOICE,
    ]
    # Las de compras (Bloque 9b), detrás de todas, por lo mismo.
    assert ROUTE_TOOLS[AgentRoute.CHAT][-3:] == (
        ToolName.SEARCH_SUPPLIERS,
        ToolName.TOTAL_PURCHASED,
        ToolName.COST_PRICE,
    )
    # Una escritura nunca se ejecuta en el bucle: solo se propone.
    policy = TurnToolPolicy.for_route(AgentRoute.CHAT)
    assert {policy.decide(name.value) for name in WRITE_TOOLS} == {ToolDecision.PROPOSE}


@pytest.mark.req("RN-05")
def test_la_lista_de_la_ruta_es_fija_y_siempre_en_el_mismo_orden():
    # El prefijo del prompt caching (sistema y herramientas) no cambia entre turnos.
    first = offered_tools(AgentRoute.CHAT)
    assert first == offered_tools(AgentRoute.CHAT)
    assert tuple(spec.name for spec in first) == ROUTE_TOOLS[AgentRoute.CHAT]
    narrowed = TurnToolPolicy.for_route(AgentRoute.CHAT, frozenset({ToolName.SEARCH_CUSTOMERS}))
    assert narrowed.offered == ROUTE_TOOLS[AgentRoute.CHAT]


# ------------------------------------------------------ lista blanca del turno


@pytest.mark.req("RN-05")
@pytest.mark.owasp("LLM01")
@pytest.mark.parametrize(
    "requested",
    ["borrar_facturas", "proponer_factura", "total_facturado", "eval", ""],
)
def test_llm01_una_llamada_fuera_de_la_lista_blanca_se_rechaza(requested):
    policy = TurnToolPolicy.for_route(AgentRoute.CHAT, frozenset({ToolName.SEARCH_CUSTOMERS}))
    decision = policy.decide(requested)
    assert decision is ToolDecision.NOT_PERMITTED
    assert not decision.allowed


@pytest.mark.req("RN-05")
def test_la_lista_blanca_no_permite_lo_que_la_ruta_no_ofrece():
    with pytest.raises(InvalidToolPolicyError, match="no se ofrece"):
        TurnToolPolicy(
            offered=(ToolName.SEARCH_CUSTOMERS,),
            permitted=frozenset({ToolName.PROPOSE_INVOICE}),
        )
    with pytest.raises(InvalidToolPolicyError, match="dos veces"):
        TurnToolPolicy(
            offered=(ToolName.USUAL_PRICE, ToolName.USUAL_PRICE),
            permitted=frozenset({ToolName.USUAL_PRICE}),
        )


@pytest.mark.req("RN-05")
@pytest.mark.req("RN-04")
@pytest.mark.owasp("LLM01")
@pytest.mark.owasp("LLM06")
def test_llm01_tras_un_resultado_sospechoso_no_se_permite_ninguna_escritura():
    policy = _policy_with_everything().after_result(suspicious=True)
    for name in WRITE_TOOLS:
        decision = policy.decide(name.value)
        assert decision is ToolDecision.WRITE_AFTER_SUSPICIOUS
        assert not decision.allowed
    # Las de lectura siguen: el usuario sigue pudiendo consultar.
    assert {policy.decide(name.value) for name in READ_TOOLS} == {ToolDecision.EXECUTE}
    # Y no se olvida: un resultado limpio después no lo deshace.
    assert policy.after_result(suspicious=False).decide("proponer_cobro") is (
        ToolDecision.WRITE_AFTER_SUSPICIOUS
    )


@pytest.mark.req("RN-05")
def test_un_resultado_limpio_no_cambia_la_politica():
    policy = _policy_with_everything()
    assert policy.after_result(suspicious=False) is policy


@pytest.mark.req("RN-04")
@pytest.mark.req("RN-05")
@given(
    permitted=st.frozensets(st.sampled_from(ALL_TOOLS)),
    suspicious=st.lists(st.booleans(), max_size=5),
    requested=st.one_of(st.sampled_from([name.value for name in ALL_TOOLS]), st.text(max_size=30)),
)
def test_ninguna_secuencia_de_resultados_permite_ejecutar_una_escritura(
    permitted, suspicious, requested
):
    policy = _policy_with_everything(permitted=permitted)
    for flag in suspicious:
        policy = policy.after_result(suspicious=flag)
    decision = policy.decide(requested)
    spec = find_tool(requested)
    if decision.allowed:
        assert spec is not None
        assert spec.name in permitted
    if spec is not None and spec.kind is ToolKind.WRITE:
        assert decision is not ToolDecision.EXECUTE
        if any(suspicious):
            assert not decision.allowed


# -------------------------------------------------------- parámetros trazados


@pytest.mark.req("RF-CO-07")
@pytest.mark.owasp("LLM02")
def test_llm02_la_traza_solo_guarda_parametros_sin_texto_libre():
    client = uuid4()
    traced = traced_arguments(
        TOOL_CATALOG[ToolName.TOTAL_INVOICED],
        {
            "cliente_id": client,
            "desde": date(2026, 1, 1),
            "hasta": "2026-03-31",
            "agrupar_por": "mes",
            "nota": "para Marta López",
        },
    )
    assert traced == {
        "cliente_id": str(client),
        "desde": "2026-01-01",
        "hasta": "2026-03-31",
        "agrupar_por": "mes",
    }


@pytest.mark.req("RF-CO-07")
@pytest.mark.owasp("LLM02")
@pytest.mark.parametrize("name", [ToolName.SEARCH_CUSTOMERS, ToolName.USUAL_PRICE])
def test_llm02_las_herramientas_de_texto_no_trazan_su_texto(name):
    assert traced_arguments(TOOL_CATALOG[name], {"texto": "ana", "concepto": "punto"}) == {}


@pytest.mark.req("RF-CO-07")
@pytest.mark.owasp("LLM02")
def test_llm02_un_parametro_declarado_con_texto_libre_tampoco_se_traza():
    spec = TOOL_CATALOG[ToolName.PROPOSE_PAYMENT]
    traced = traced_arguments(
        spec,
        {
            "factura_id": "no es un id: Marta López",
            "importe": Decimal("1250.00"),
            "fecha": datetime(2026, 12, 4, 10, tzinfo=UTC),
            "forma": "Transferencia a Marta",
        },
    )
    assert traced == {"importe": "1250.00"}


@pytest.mark.req("RF-CO-07")
@pytest.mark.parametrize(
    "value",
    [0.5, Decimal("NaN"), Decimal("1E+20"), b"bytes", ["lista"], {"a": 1}, object()],
)
def test_lo_que_no_es_un_escalar_trazable_no_va_a_la_traza(value):
    spec = TOOL_CATALOG[ToolName.CUSTOMER_RANKING]
    assert traced_arguments(spec, {"limite": value}) == {}


@pytest.mark.req("RF-CO-07")
def test_los_escalares_sin_texto_van_tal_cual():
    spec = TOOL_CATALOG[ToolName.OUTSTANDING_PAYMENTS]
    assert traced_arguments(spec, {"solo_vencidas": True, "cliente_id": None}) == {
        "solo_vencidas": True,
        "cliente_id": None,
    }
    ranking = TOOL_CATALOG[ToolName.CUSTOMER_RANKING]
    assert traced_arguments(ranking, {"limite": 5}) == {"limite": 5}


@pytest.mark.req("RF-CO-07")
@pytest.mark.owasp("LLM02")
@given(st.text(max_size=60))
def test_llm02_ninguna_cadena_con_espacios_mayusculas_o_tildes_va_a_la_traza(text):
    spec = TOOL_CATALOG[ToolName.TOTAL_INVOICED]
    traced = traced_arguments(spec, {"agrupar_por": text})
    if traced:
        value = traced["agrupar_por"]
        assert isinstance(value, str)
        assert TRACEABLE_STRING.fullmatch(value)
        assert value.isascii()
        assert not any(char.isspace() or char.isupper() for char in value)
