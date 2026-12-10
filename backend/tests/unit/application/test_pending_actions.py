"""Confirmar y descartar propuestas del agente con el doble en memoria (ADR-018, RN-04).

Las propuestas se crean directamente en el repositorio: aún no hay
herramientas de escritura. El ejecutor es falso y apunta lo que ejecuta.
"""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from kapataz.application.agent.action_executors import PendingActionExecutors
from kapataz.application.use_cases.pending_actions.common import (
    PendingActionNotExecutableError,
    PendingActionNotFoundError,
)
from kapataz.application.use_cases.pending_actions.confirm_pending_action import (
    ConfirmPendingAction,
)
from kapataz.application.use_cases.pending_actions.discard_pending_action import (
    DiscardPendingAction,
)
from kapataz.domain.accounts.errors import SubscriptionInactiveError
from kapataz.domain.accounts.model import AuthenticatedUser, SessionId, TenantId, UserId
from kapataz.domain.assistant.errors import (
    InvalidPendingActionTransitionError,
    PendingActionExpiredError,
    PendingActionRejectedError,
)
from kapataz.domain.assistant.ids import PendingActionId
from kapataz.domain.assistant.pending_action import (
    PENDING_ACTION_TTL,
    PendingActionSignature,
    PendingActionStatus,
)
from kapataz.domain.assistant.tools import ToolName
from kapataz.domain.billing.errors import InvoiceNotFoundError
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.pending_action_support import (
    OTHER_SIGNER,
    SIGNER,
    RecordingExecutor,
    executors_with,
    proposal,
    store,
    stored,
)

pytestmark = pytest.mark.req("RN-04")

NOW = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)
USER = AuthenticatedUser(
    user_id=UserId(UUID(int=2)),
    tenant_id=TenantId(UUID(int=1)),
    email="ana@example.com",
    session_id=SessionId(UUID(int=3)),
)
# Otro usuario de la misma cuenta y uno de otra cuenta.
COLLEAGUE = replace(USER, user_id=UserId(UUID(int=4)), session_id=SessionId(UUID(int=5)))
STRANGER = AuthenticatedUser(
    user_id=UserId(UUID(int=12)),
    tenant_id=TenantId(UUID(int=11)),
    email="luis@example.com",
    session_id=SessionId(UUID(int=13)),
)


class Setup:
    def __init__(self, executors: PendingActionExecutors | None = None) -> None:
        self.factory = MemoryUnitOfWorkFactory()
        self.clock = FrozenClock(NOW)
        self.executor = RecordingExecutor()
        self.subscriptions = FakeSubscriptions()
        self.confirm = ConfirmPendingAction(
            self.factory,
            self.clock,
            SIGNER,
            executors if executors is not None else executors_with(self.executor),
            self.subscriptions,
        )
        self.discard = DiscardPendingAction(self.factory, self.clock)

    def add(self, *, signer=SIGNER, user: AuthenticatedUser = USER):
        return asyncio.run(
            store(self.factory, proposal(user.tenant_id, user.user_id, at=NOW, signer=signer))
        )

    def stored(self, action):
        return asyncio.run(stored(self.factory, action))


def test_confirmar_ejecuta_la_propuesta_una_vez_y_la_deja_ejecutada():
    setup = Setup()
    action = setup.add()
    setup.clock.advance(timedelta(minutes=5))

    result = asyncio.run(setup.confirm.execute(USER, action.id))

    assert result.status is PendingActionStatus.EXECUTED
    assert result.resolved_at == result.executed_at == NOW + timedelta(minutes=5)
    assert setup.executor.executed == [action.id]
    assert setup.executor.tenants == [USER.tenant_id]
    assert setup.stored(action) == result
    # La fila se bloquea antes de decidir nada (doble clic, ADR-018).
    assert f"pending_action:{action.id}" in setup.factory.lock_log


@pytest.mark.owasp("LLM06")
def test_un_segundo_confirmar_devuelve_el_primer_resultado_sin_repetir_nada():
    setup = Setup()
    action = setup.add()
    first = asyncio.run(setup.confirm.execute(USER, action.id))
    setup.clock.advance(timedelta(minutes=1))

    second = asyncio.run(setup.confirm.execute(USER, action.id))

    assert second == first
    assert setup.executor.executed == [action.id]


def test_sin_ejecutor_para_la_herramienta_es_un_error_tipado_y_sigue_pendiente():
    setup = Setup(executors=PendingActionExecutors())
    action = setup.add()

    with pytest.raises(PendingActionNotExecutableError):
        asyncio.run(setup.confirm.execute(USER, action.id))

    assert setup.stored(action).status is PendingActionStatus.PENDING


def test_si_el_ejecutor_falla_no_queda_nada_confirmado():
    setup = Setup()
    setup.executor.error = InvoiceNotFoundError("La factura no existe.")
    action = setup.add()

    with pytest.raises(InvoiceNotFoundError):
        asyncio.run(setup.confirm.execute(USER, action.id))

    assert setup.stored(action).status is PendingActionStatus.PENDING


@pytest.mark.owasp("LLM06")
def test_confirmar_una_propuesta_caducada_la_marca_caducada_y_no_ejecuta():
    setup = Setup()
    action = setup.add()
    setup.clock.advance(PENDING_ACTION_TTL)

    with pytest.raises(PendingActionExpiredError):
        asyncio.run(setup.confirm.execute(USER, action.id))

    expired = setup.stored(action)
    assert expired.status is PendingActionStatus.EXPIRED
    assert expired.resolved_at == NOW + PENDING_ACTION_TTL
    assert setup.executor.executed == []
    # Una vez caducada, sigue diciendo que ha caducado.
    with pytest.raises(PendingActionExpiredError):
        asyncio.run(setup.confirm.execute(USER, action.id))
    with pytest.raises(PendingActionExpiredError):
        asyncio.run(setup.discard.execute(USER, action.id))


@pytest.mark.owasp("A04")
def test_una_firma_que_no_cuadra_se_rechaza_y_no_ejecuta(caplog):
    setup = Setup()
    action = setup.add(signer=OTHER_SIGNER)

    with pytest.raises(PendingActionRejectedError):
        asyncio.run(setup.confirm.execute(USER, action.id))

    assert setup.stored(action).status is PendingActionStatus.PENDING
    assert setup.executor.executed == []
    assert "accion_pendiente_firma_no_valida" in caplog.text
    # Solo identificadores: nada del contenido.
    assert "1250.00" not in caplog.text


@pytest.mark.owasp("A04")
def test_una_firma_manipulada_en_el_repositorio_se_rechaza():
    setup = Setup()
    action = setup.add()
    forged = replace(action, signature=PendingActionSignature("0" * 64))
    setup.factory.state.pending_actions[action.id] = forged

    with pytest.raises(PendingActionRejectedError):
        asyncio.run(setup.confirm.execute(USER, action.id))

    assert setup.executor.executed == []


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
@pytest.mark.parametrize("intruder", [COLLEAGUE, STRANGER], ids=["otro_usuario", "otra_cuenta"])
def test_la_propuesta_de_otro_usuario_o_de_otra_cuenta_no_existe(intruder):
    setup = Setup()
    action = setup.add()

    with pytest.raises(PendingActionNotFoundError):
        asyncio.run(setup.confirm.execute(intruder, action.id))
    with pytest.raises(PendingActionNotFoundError):
        asyncio.run(setup.discard.execute(intruder, action.id))

    assert setup.stored(action).status is PendingActionStatus.PENDING
    assert setup.executor.executed == []


@pytest.mark.req("RN-10")
def test_una_propuesta_que_no_existe_da_el_mismo_error():
    setup = Setup()

    with pytest.raises(PendingActionNotFoundError):
        asyncio.run(setup.confirm.execute(USER, PendingActionId(uuid4())))
    with pytest.raises(PendingActionNotFoundError):
        asyncio.run(setup.discard.execute(USER, PendingActionId(uuid4())))


@pytest.mark.req("RN-12")
def test_confirmar_exige_la_suscripcion_activa_y_descartar_no():
    setup = Setup()
    action = setup.add()
    setup.subscriptions.deactivate(USER.tenant_id)

    with pytest.raises(SubscriptionInactiveError):
        asyncio.run(setup.confirm.execute(USER, action.id))
    discarded = asyncio.run(setup.discard.execute(USER, action.id))

    assert discarded.status is PendingActionStatus.DISCARDED


def test_descartar_dos_veces_devuelve_lo_mismo():
    setup = Setup()
    action = setup.add()
    setup.clock.advance(timedelta(minutes=3))

    first = asyncio.run(setup.discard.execute(USER, action.id))
    setup.clock.advance(timedelta(minutes=1))
    second = asyncio.run(setup.discard.execute(USER, action.id))

    assert first.status is PendingActionStatus.DISCARDED
    assert second == first
    assert first.resolved_at == NOW + timedelta(minutes=3)


def test_descartar_tras_confirmar_no_se_puede():
    setup = Setup()
    action = setup.add()
    asyncio.run(setup.confirm.execute(USER, action.id))

    with pytest.raises(InvalidPendingActionTransitionError):
        asyncio.run(setup.discard.execute(USER, action.id))

    assert setup.stored(action).status is PendingActionStatus.EXECUTED


def test_confirmar_tras_descartar_no_ejecuta():
    setup = Setup()
    action = setup.add()
    asyncio.run(setup.discard.execute(USER, action.id))

    with pytest.raises(InvalidPendingActionTransitionError):
        asyncio.run(setup.confirm.execute(USER, action.id))

    assert setup.executor.executed == []


def test_descartar_una_propuesta_caducada_la_marca_caducada():
    setup = Setup()
    action = setup.add()
    setup.clock.advance(PENDING_ACTION_TTL + timedelta(seconds=1))

    with pytest.raises(PendingActionExpiredError):
        asyncio.run(setup.discard.execute(USER, action.id))

    assert setup.stored(action).status is PendingActionStatus.EXPIRED


@pytest.mark.owasp("LLM06")
def test_el_registro_de_ejecutores_solo_admite_herramientas_de_escritura():
    with pytest.raises(ValueError, match="solo lee"):
        PendingActionExecutors({ToolName.TOTAL_INVOICED: RecordingExecutor()})

    assert PendingActionExecutors().get(ToolName.PROPOSE_PAYMENT) is None
    assert "tools=0" in repr(PendingActionExecutors())
