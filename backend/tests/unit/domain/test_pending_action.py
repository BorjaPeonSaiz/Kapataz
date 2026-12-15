"""PendingAction: propuesta firmada, con caducidad y una sola ejecución (ADR-018, RN-04)."""

import hashlib
import hmac
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.assistant.errors import (
    InvalidPendingActionError,
    InvalidPendingActionTransitionError,
    PendingActionAlreadyConfirmedError,
    PendingActionExpiredError,
    PendingActionRejectedError,
)
from kapataz.domain.assistant.ids import AgentRunId, ConversationId, PendingActionId
from kapataz.domain.assistant.pending_action import (
    MAX_PAYLOAD_LENGTH,
    PENDING_ACTION_TTL,
    SIGNING_FORMAT,
    ExecutionResult,
    ExecutionResultKind,
    PayloadFingerprint,
    PendingAction,
    PendingActionSignature,
    PendingActionStatus,
    canonical_payload,
)
from kapataz.domain.assistant.tools import ToolName
from kapataz.infrastructure.clock import FrozenClock

pytestmark = pytest.mark.req("RN-04")

START = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
TENANT = TenantId(uuid4())
USER = UserId(uuid4())
ARGUMENTS = {
    "factura_id": "8f0c1f8e-6b8a-4a9e-9d7e-2b8f3f0a1c55",
    "importe": "1250.00",
    "fecha": "2026-12-04",
    "forma": "transfer",
}


class DictSigner:
    """Firma de pruebas con HMAC real y una clave fija; cuenta las verificaciones."""

    def __init__(self, key: bytes = b"k" * 32) -> None:
        self._key = key
        self.verified = 0

    def sign(self, message: bytes) -> PendingActionSignature:
        return PendingActionSignature(hmac.new(self._key, message, hashlib.sha256).hexdigest())

    def verify(self, message: bytes, signature: PendingActionSignature) -> bool:
        self.verified += 1
        return hmac.compare_digest(self.sign(message).value, signature.value)


class ExplodingSigner(DictSigner):
    def verify(self, message: bytes, signature: PendingActionSignature) -> bool:
        raise RuntimeError("el almacén de secretos no responde")


class TruthySigner(DictSigner):
    def verify(self, message: bytes, signature: PendingActionSignature) -> bool:
        return "sí"  # type: ignore[return-value]


# Lo que crea el ejecutor de la herramienta de las pruebas (``proponer_cobro``).
RESULT = ExecutionResult(ExecutionResultKind.PAYMENT, uuid4())


def _propose(clock=None, signer=None, **overrides) -> PendingAction:
    params: dict[str, Any] = {
        "id": PendingActionId(uuid4()),
        "tenant_id": TENANT,
        "user_id": USER,
        "conversation_id": ConversationId(uuid4()),
        "agent_run_id": AgentRunId(uuid4()),
        "tool": ToolName.PROPOSE_PAYMENT,
        "arguments": ARGUMENTS,
        "clock": clock or FrozenClock(START),
        "signer": signer or DictSigner(),
    }
    params.update(overrides)
    return PendingAction.propose(**params)


# ----------------------------------------------------------------- creación


def test_la_propuesta_nace_pendiente_firmada_y_caduca_a_los_30_minutos():
    signer = DictSigner()
    action = _propose(signer=signer)
    assert action.status is PendingActionStatus.PENDING
    assert action.created_at == START
    assert action.expires_at == START + timedelta(minutes=30) == START + PENDING_ACTION_TTL
    assert action.resolved_at is None
    assert action.executed_at is None
    assert signer.verify(action.signing_message(), action.signature)
    assert action.arguments == ARGUMENTS
    assert action.fingerprint == PayloadFingerprint.of(action.payload)


def test_el_mensaje_firmado_liga_cuenta_usuario_conversacion_herramienta_y_horas():
    action = _propose()
    lines = action.signing_message().decode("utf-8").split("\n")
    assert lines == [
        SIGNING_FORMAT,
        str(action.id),
        str(TENANT),
        str(USER),
        str(action.conversation_id),
        "proponer_cobro",
        action.fingerprint.value,
        "2026-12-04T10:00:00.000000+00:00",
        "2026-12-04T10:30:00.000000+00:00",
    ]


@pytest.mark.owasp("LLM06")
@pytest.mark.parametrize("tool", [ToolName.LIST_INVOICES, ToolName.SEARCH_SIMILAR_WORK])
def test_llm06_una_herramienta_de_lectura_no_propone_acciones(tool):
    with pytest.raises(InvalidPendingActionError, match="escritura"):
        _propose(tool=tool)


def test_el_contenido_no_se_ve_en_el_repr():
    action = _propose(arguments={"cliente": "Marta López García", "lineas": []})
    assert "Marta" not in repr(action)


@pytest.mark.parametrize(
    "arguments",
    [{"importe": 12.5}, {"lineas": [{"precio": 0.1}]}, {1: "a"}, {"x": {1, 2}}, {"x": b"b"}],
    ids=["float", "float-anidado", "clave-no-texto", "conjunto", "bytes"],
)
def test_el_contenido_solo_admite_json_exacto(arguments):
    with pytest.raises(InvalidPendingActionError):
        canonical_payload(arguments)


def test_el_contenido_tiene_tope():
    with pytest.raises(InvalidPendingActionError, match="pasa de"):
        canonical_payload({"texto": "x" * MAX_PAYLOAD_LENGTH})


def test_un_contenido_con_caracteres_que_no_son_utf8_se_rechaza():
    with pytest.raises(InvalidPendingActionError, match="UTF-8"):
        canonical_payload({"texto": "\ud800"})


@given(
    st.dictionaries(
        st.text(max_size=8),
        st.recursive(
            st.none() | st.booleans() | st.integers() | st.text(max_size=12),
            lambda children: (
                st.lists(children, max_size=3) | st.dictionaries(st.text(max_size=5), children)
            ),
            max_leaves=10,
        ),
        max_size=6,
    )
)
def test_el_contenido_canonico_no_depende_del_orden_de_las_claves(arguments):
    try:
        canonical = canonical_payload(arguments)
    except InvalidPendingActionError:
        return  # Un sustituto suelto no se puede firmar; ya lo cubre otra prueba.
    reordered = dict(reversed(list(arguments.items())))
    assert canonical_payload(reordered) == canonical
    action = _propose(arguments=arguments)
    assert action.arguments == arguments
    assert action.payload == canonical


# ------------------------------------------------------------- confirmación


def test_confirmar_a_tiempo_con_la_firma_valida():
    clock = FrozenClock(START)
    action = _propose(clock=clock)
    clock.advance(timedelta(minutes=29, seconds=59))
    confirmed = action.confirm(tenant_id=TENANT, user_id=USER, clock=clock, signer=DictSigner())
    assert confirmed.status is PendingActionStatus.CONFIRMED
    assert confirmed.resolved_at == clock.now()
    assert action.status is PendingActionStatus.PENDING  # inmutable: devuelve otra


@pytest.mark.owasp("LLM06")
@pytest.mark.parametrize("late", [timedelta(minutes=30), timedelta(days=3)])
def test_llm06_pending_action_caducada(late):
    clock = FrozenClock(START)
    action = _propose(clock=clock)
    clock.advance(late)
    with pytest.raises(PendingActionExpiredError):
        action.confirm(tenant_id=TENANT, user_id=USER, clock=clock, signer=DictSigner())
    with pytest.raises(PendingActionExpiredError):
        action.discard(tenant_id=TENANT, user_id=USER, clock=clock)
    expired = action.expire(clock=clock)
    assert expired.status is PendingActionStatus.EXPIRED
    with pytest.raises(InvalidPendingActionTransitionError):
        expired.confirm(tenant_id=TENANT, user_id=USER, clock=clock, signer=DictSigner())


def test_no_se_da_por_caducada_antes_de_tiempo():
    clock = FrozenClock(START)
    action = _propose(clock=clock)
    clock.advance(timedelta(minutes=10))
    with pytest.raises(InvalidPendingActionTransitionError, match="aún no ha caducado"):
        action.expire(clock=clock)


@pytest.mark.owasp("A04")
@pytest.mark.parametrize(
    "tamper",
    [
        lambda a: replace(a, user_id=UserId(uuid4())),
        lambda a: replace(a, conversation_id=ConversationId(uuid4())),
        lambda a: replace(a, id=PendingActionId(uuid4())),
        lambda a: replace(a, tool=ToolName.PROPOSE_INVOICE),
        lambda a: replace(a, expires_at=a.expires_at - timedelta(seconds=1)),
        lambda a: replace(
            a,
            payload=canonical_payload({**ARGUMENTS, "importe": "9999.00"}),
            fingerprint=PayloadFingerprint.of(
                canonical_payload({**ARGUMENTS, "importe": "9999.00"})
            ),
        ),
        lambda a: replace(a, signature=PendingActionSignature("0" * 64)),
    ],
    ids=["usuario", "conversacion", "id", "herramienta", "caducidad", "contenido", "firma"],
)
def test_a04_firma_alterada_rechazada(tamper):
    action = tamper(_propose())
    # Con el usuario alterado, el que confirma es el de la propuesta alterada.
    with pytest.raises(PendingActionRejectedError):
        action.confirm(
            tenant_id=action.tenant_id,
            user_id=action.user_id,
            clock=FrozenClock(START),
            signer=DictSigner(),
        )


@pytest.mark.owasp("A04")
def test_a04_una_firma_con_otra_clave_no_vale():
    action = _propose(signer=DictSigner(b"o" * 32))
    with pytest.raises(PendingActionRejectedError):
        action.confirm(
            tenant_id=TENANT, user_id=USER, clock=FrozenClock(START), signer=DictSigner()
        )


@pytest.mark.owasp("A01")
@pytest.mark.parametrize(
    ("tenant", "user"),
    [(TenantId(uuid4()), USER), (TENANT, UserId(uuid4()))],
    ids=["otra-cuenta", "otro-usuario"],
)
def test_a01_solo_la_confirma_o_descarta_quien_la_recibio(tenant, user):
    action = _propose()
    clock = FrozenClock(START)
    with pytest.raises(PendingActionRejectedError):
        action.confirm(tenant_id=tenant, user_id=user, clock=clock, signer=DictSigner())
    with pytest.raises(PendingActionRejectedError):
        action.discard(tenant_id=tenant, user_id=user, clock=clock)


@pytest.mark.owasp("A10")
@pytest.mark.parametrize("signer", [ExplodingSigner(), TruthySigner()], ids=["lanza", "no-bool"])
def test_a10_verificacion_falla_cerrada(signer):
    action = _propose()
    with pytest.raises(PendingActionRejectedError):
        action.confirm(tenant_id=TENANT, user_id=USER, clock=FrozenClock(START), signer=signer)


# ---------------------------------------------------------- una sola ejecución


def test_se_ejecuta_una_sola_vez():
    clock = FrozenClock(START)
    signer = DictSigner()
    confirmed = _propose(clock=clock).confirm(
        tenant_id=TENANT, user_id=USER, clock=clock, signer=signer
    )
    # Doble clic: el segundo Confirmar no vuelve a confirmar.
    with pytest.raises(PendingActionAlreadyConfirmedError):
        confirmed.confirm(tenant_id=TENANT, user_id=USER, clock=clock, signer=signer)
    clock.advance(timedelta(seconds=2))
    executed = confirmed.mark_executed(clock=clock, result=RESULT)
    assert executed.status is PendingActionStatus.EXECUTED
    assert executed.executed_at == START + timedelta(seconds=2)
    with pytest.raises(InvalidPendingActionTransitionError):
        executed.mark_executed(clock=clock, result=RESULT)
    with pytest.raises(PendingActionAlreadyConfirmedError):
        executed.confirm(tenant_id=TENANT, user_id=USER, clock=clock, signer=signer)


def test_una_pendiente_no_se_ejecuta_sin_confirmar():
    with pytest.raises(InvalidPendingActionTransitionError):
        _propose().mark_executed(clock=FrozenClock(START), result=RESULT)


def test_descartar_es_definitivo():
    clock = FrozenClock(START)
    discarded = _propose(clock=clock).discard(tenant_id=TENANT, user_id=USER, clock=clock)
    assert discarded.status is PendingActionStatus.DISCARDED
    with pytest.raises(InvalidPendingActionTransitionError):
        discarded.confirm(tenant_id=TENANT, user_id=USER, clock=clock, signer=DictSigner())
    with pytest.raises(InvalidPendingActionTransitionError):
        discarded.mark_executed(clock=clock, result=RESULT)
    with pytest.raises(InvalidPendingActionTransitionError):
        discarded.discard(tenant_id=TENANT, user_id=USER, clock=clock)


_STEPS = ("confirm", "discard", "expire", "execute", "wait")


@given(st.lists(st.sampled_from(_STEPS), max_size=8))
def test_ninguna_secuencia_de_pasos_ejecuta_dos_veces_ni_sin_confirmar_a_tiempo(steps):
    clock = FrozenClock(START)
    signer = DictSigner()
    action = _propose(clock=clock, signer=signer)
    executions = 0
    for step in steps:
        try:
            match step:
                case "confirm":
                    action = action.confirm(
                        tenant_id=TENANT, user_id=USER, clock=clock, signer=signer
                    )
                case "discard":
                    action = action.discard(tenant_id=TENANT, user_id=USER, clock=clock)
                case "expire":
                    action = action.expire(clock=clock)
                case "execute":
                    action = action.mark_executed(clock=clock, result=RESULT)
                    executions += 1
                case _:
                    clock.advance(timedelta(minutes=11))
        except (
            InvalidPendingActionTransitionError,
            PendingActionExpiredError,
            PendingActionAlreadyConfirmedError,
        ):
            pass
    assert executions <= 1
    if action.status is PendingActionStatus.EXECUTED:
        assert action.resolved_at is not None
        assert action.resolved_at < action.expires_at


# -------------------------------------------------------- estados imposibles


@pytest.mark.parametrize(
    "change",
    [
        {"status": PendingActionStatus.CONFIRMED},
        {"resolved_at": START},
        {"executed_at": START},
        {"expires_at": START + timedelta(minutes=31)},
        {"expires_at": START},
        {"created_at": datetime(2026, 12, 4, 10, 0)},  # noqa: DTZ001 - sin zona a propósito
        {"payload": '{"importe": "1250.00"}'},
        {"payload": "[]", "fingerprint": PayloadFingerprint.of("[]")},
        {"payload": "no es json"},
        {"status": PendingActionStatus.EXPIRED, "resolved_at": START + timedelta(minutes=1)},
        {"fingerprint": PayloadFingerprint.of("{}")},
        {"status": PendingActionStatus.DISCARDED, "resolved_at": START - timedelta(seconds=1)},
        {
            "status": PendingActionStatus.EXECUTED,
            "resolved_at": START + timedelta(minutes=2),
            "executed_at": START + timedelta(minutes=1),
        },
    ],
    ids=[
        "confirmada-sin-hora",
        "pendiente-con-hora",
        "ejecucion-sin-estado",
        "caducidad-larga",
        "caducidad-nula",
        "sin-zona",
        "no-canonico",
        "no-objeto",
        "no-json",
        "caducada-a-tiempo",
        "huella-de-otro-contenido",
        "resuelta-antes-de-crearse",
        "ejecutada-antes-de-confirmarse",
    ],
)
def test_no_se_representa_un_estado_imposible(change):
    with pytest.raises(InvalidPendingActionError):
        replace(_propose(), **change)


@pytest.mark.parametrize("kind", [PayloadFingerprint, PendingActionSignature])
@pytest.mark.parametrize(
    "value",
    ["", "A" * 64, "a" * 63, "a" * 65, "g" * 64, " " + "a" * 63],
    ids=["vacia", "mayusculas", "corta", "larga", "no-hex", "con-espacio"],
)
def test_huella_y_firma_solo_admiten_sha256_en_hexadecimal(kind, value):
    with pytest.raises(InvalidPendingActionError):
        kind(value)


def test_huella_y_firma_se_escriben_como_su_valor():
    action = _propose()
    assert str(action.fingerprint) == action.fingerprint.value
    assert str(action.signature) == action.signature.value
