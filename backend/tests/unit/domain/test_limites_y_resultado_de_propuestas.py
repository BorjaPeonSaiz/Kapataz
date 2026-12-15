"""Límites de las propuestas del agente y resultado guardado del ejecutor (P10 y D5 del Bloque 7).

Una propuesta por turno y tres vivas por conversación (S6-15), y lo que creó
el ejecutor guardado en la propia ``PendingAction`` (ADR-018).
"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.assistant.errors import (
    InvalidPendingActionError,
    InvalidToolPolicyError,
)
from kapataz.domain.assistant.ids import AgentRunId, ConversationId, PendingActionId
from kapataz.domain.assistant.pending_action import (
    MAX_DECISIONS_PER_MINUTE,
    RESULT_KIND_BY_TOOL,
    ExecutionResult,
    ExecutionResultKind,
    PendingAction,
    PendingActionStatus,
)
from kapataz.domain.assistant.policy import (
    MAX_LIVE_PROPOSALS_PER_CONVERSATION,
    MAX_PROPOSALS_PER_TURN,
    AgentRoute,
    ToolDecision,
    TurnToolPolicy,
)
from kapataz.domain.assistant.tools import TOOL_CATALOG, ToolKind, ToolName
from kapataz.infrastructure.clock import FrozenClock
from tests.unit.domain.test_pending_action import DictSigner

ALL_TOOLS = tuple(ToolName)
START = datetime(2026, 12, 10, 10, tzinfo=UTC)
TENANT = TenantId(uuid4())
USER = UserId(uuid4())


def _policy(live: int = 0) -> TurnToolPolicy:
    return TurnToolPolicy(offered=ALL_TOOLS, permitted=frozenset(ALL_TOOLS), live_proposals=live)


# ------------------------------------------------------------------ límites, P10


@pytest.mark.req("RN-04")
@pytest.mark.owasp("LLM06")
def test_los_limites_son_los_aprobados():
    assert (MAX_PROPOSALS_PER_TURN, MAX_LIVE_PROPOSALS_PER_CONVERSATION) == (1, 3)
    assert MAX_DECISIONS_PER_MINUTE == 10


@pytest.mark.req("RN-04")
@pytest.mark.owasp("LLM06")
def test_una_sola_propuesta_por_turno():
    policy = _policy()
    assert policy.decide("proponer_presupuesto") is ToolDecision.PROPOSE
    after = policy.after_proposal()
    decision = after.decide("proponer_presupuesto")
    assert decision is ToolDecision.PROPOSAL_LIMIT
    assert not decision.allowed
    # Las consultas siguen.
    assert after.decide("buscar_clientes") is ToolDecision.EXECUTE


@pytest.mark.req("RN-04")
@pytest.mark.owasp("LLM06")
def test_con_tres_propuestas_vivas_en_la_conversacion_no_se_propone_mas():
    assert _policy(live=2).decide("proponer_presupuesto") is ToolDecision.PROPOSE
    assert _policy(live=3).decide("proponer_presupuesto") is ToolDecision.PROPOSAL_LIMIT
    chat = TurnToolPolicy.for_route(AgentRoute.CHAT, live_proposals=5)
    assert chat.live_proposals == 5


@pytest.mark.req("RN-04")
@pytest.mark.req("RN-05")
def test_tras_un_sospechoso_manda_el_rechazo_por_sospechoso():
    policy = _policy(live=3).after_result(suspicious=True)
    assert policy.decide("proponer_presupuesto") is ToolDecision.WRITE_AFTER_SUSPICIOUS


@pytest.mark.req("RN-04")
def test_las_propuestas_se_cuentan_desde_cero():
    with pytest.raises(InvalidToolPolicyError):
        _policy(live=-1)
    with pytest.raises(InvalidToolPolicyError):
        replace(_policy(), proposals_made=-1)


@pytest.mark.req("RN-04")
@pytest.mark.owasp("LLM06")
@given(live=st.integers(min_value=0, max_value=6), made=st.integers(min_value=0, max_value=4))
def test_nunca_se_pasa_de_los_limites(live, made):
    policy = _policy(live=live)
    for _ in range(made):
        policy = policy.after_proposal()
    allowed = policy.decide("proponer_presupuesto") is ToolDecision.PROPOSE
    assert allowed == (made < MAX_PROPOSALS_PER_TURN and live + made < 3)


# ------------------------------------------------------------------ resultado, D5


def _executed(tool: ToolName = ToolName.PROPOSE_QUOTE, result: ExecutionResult | None = None):
    result = result or ExecutionResult(ExecutionResultKind.QUOTE, uuid4())
    clock = FrozenClock(START)
    signer = DictSigner()
    action = PendingAction.propose(
        id=PendingActionId(uuid4()),
        tenant_id=TENANT,
        user_id=USER,
        conversation_id=ConversationId(uuid4()),
        agent_run_id=AgentRunId(uuid4()),
        tool=tool,
        arguments={"cliente": "[CLIENTE_1]"},
        clock=clock,
        signer=signer,
    )
    clock.advance(timedelta(minutes=1))
    confirmed = action.confirm(tenant_id=TENANT, user_id=USER, clock=clock, signer=signer)
    return confirmed, confirmed.mark_executed(clock=clock, result=result)


@pytest.mark.req("RN-04")
def test_la_ejecutada_guarda_lo_que_creo():
    created = ExecutionResult(ExecutionResultKind.QUOTE, uuid4())
    _, executed = _executed(result=created)
    assert executed.status is PendingActionStatus.EXECUTED
    assert executed.result == created


@pytest.mark.req("RN-04")
def test_el_resultado_es_de_lo_que_crea_la_herramienta():
    with pytest.raises(InvalidPendingActionError):
        _executed(result=ExecutionResult(ExecutionResultKind.PAYMENT, uuid4()))
    writes = {name for name, spec in TOOL_CATALOG.items() if spec.kind is ToolKind.WRITE}
    assert set(RESULT_KIND_BY_TOOL) == writes


@pytest.mark.req("RN-04")
def test_solo_la_ejecutada_tiene_resultado():
    confirmed, _ = _executed()
    with pytest.raises(InvalidPendingActionError):
        replace(confirmed, result=ExecutionResult(ExecutionResultKind.QUOTE, uuid4()))
