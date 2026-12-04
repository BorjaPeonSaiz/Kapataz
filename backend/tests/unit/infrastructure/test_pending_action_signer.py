"""Firma HMAC-SHA256 de las propuestas del agente (ADR-018, precisiones del Bloque 6)."""

import hashlib
import hmac
import inspect
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.assistant.errors import PendingActionRejectedError
from kapataz.domain.assistant.ids import ConversationId, PendingActionId
from kapataz.domain.assistant.pending_action import PendingAction, PendingActionSignature
from kapataz.domain.assistant.tools import ToolName
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.security import pending_action_signer
from kapataz.infrastructure.security.pending_action_signer import (
    MIN_SECRET_BYTES,
    HmacPendingActionSigner,
)

pytestmark = pytest.mark.req("RN-04")

SECRET = bytes(range(32))
MESSAGE = b"kapataz.pending_action.v1\nmensaje"


@pytest.mark.owasp("A04")
def test_a04_firma_hmac_sha256_con_el_secreto():
    signature = HmacPendingActionSigner(SECRET).sign(MESSAGE)
    assert signature.value == hmac.new(SECRET, MESSAGE, hashlib.sha256).hexdigest()


@pytest.mark.owasp("A04")
def test_a04_verifica_solo_la_firma_del_mismo_mensaje_y_secreto():
    signer = HmacPendingActionSigner(SECRET)
    signature = signer.sign(MESSAGE)
    assert signer.verify(MESSAGE, signature)
    assert not signer.verify(MESSAGE + b"x", signature)
    assert not HmacPendingActionSigner(b"\x01" * 32).verify(MESSAGE, signature)
    assert not signer.verify(MESSAGE, PendingActionSignature("f" * 64))


@pytest.mark.owasp("A04")
def test_a04_compara_en_tiempo_constante():
    source = inspect.getsource(pending_action_signer)
    assert "hmac.compare_digest" in source
    assert "==" not in source


@pytest.mark.owasp("A04")
@pytest.mark.parametrize("secret", [b"", b"corto", b"x" * (MIN_SECRET_BYTES - 1)])
def test_a04_rechaza_un_secreto_corto(secret):
    with pytest.raises(ValueError, match="al menos"):
        HmacPendingActionSigner(secret)


@pytest.mark.owasp("A09")
def test_a09_el_secreto_no_sale_en_el_repr():
    text = repr(HmacPendingActionSigner(SECRET))
    assert SECRET.hex() not in text
    assert repr(SECRET) not in text


@pytest.mark.owasp("A04")
def test_a04_la_propuesta_firmada_con_el_adaptador_se_confirma_y_alterada_no():
    clock = FrozenClock(datetime(2026, 12, 4, 10, tzinfo=UTC))
    signer = HmacPendingActionSigner(SECRET)
    tenant, user = TenantId(uuid4()), UserId(uuid4())
    action = PendingAction.propose(
        id=PendingActionId(uuid4()),
        tenant_id=tenant,
        user_id=user,
        conversation_id=ConversationId(uuid4()),
        agent_run_id=None,
        tool=ToolName.PROPOSE_QUOTE,
        arguments={"cliente_id": str(uuid4()), "lineas": [{"concepto": "Alicatado"}]},
        clock=clock,
        signer=signer,
    )
    assert action.confirm(tenant_id=tenant, user_id=user, clock=clock, signer=signer).resolved_at
    with pytest.raises(PendingActionRejectedError):
        action.confirm(
            tenant_id=tenant,
            user_id=user,
            clock=clock,
            signer=HmacPendingActionSigner(b"\x02" * 32),
        )
