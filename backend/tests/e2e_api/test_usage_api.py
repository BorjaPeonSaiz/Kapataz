"""GET /api/usage: lo que Ajustes enseña del consumo de IA (RF-UC-01, ADR-028)."""

import asyncio
from uuid import uuid4

import pytest

from kapataz.application.ports.ai_usage import AiUsageEntry, AiUsageStatus
from kapataz.application.ports.structured_llm import LlmRoute
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.ai_usage.model import TokenCount
from tests.demo_support import enter_demo
from tests.documents_api_support import log_in, switch_to
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.support import Harness, harness

pytestmark = [pytest.mark.req("RF-UC-01"), pytest.mark.owasp("LLM10")]

PATH = "/api/usage"
# START es el 12/11/2026: el límite se renueva el 1/12 a las 00:00 en Madrid.
RENEWAL = "2026-12-01T00:00:00+01:00"


async def consume(h: Harness, tenant_id: TenantId, tokens: TokenCount) -> None:
    entry = AiUsageEntry(
        id=uuid4(),
        tenant_id=tenant_id,
        route=LlmRoute.CHAT,
        source_document_id=None,
        reserved_tokens=1,
        started_at=h.clock.now(),
    )
    async with h.uow_factory() as uow:
        await uow.set_tenant(tenant_id)
        await uow.ai_usage.add(entry)
        await uow.ai_usage.settle(
            entry.id,
            status=AiUsageStatus.COMPLETED,
            model="fake-llm",
            tokens=tokens,
            finished_at=h.clock.now(),
        )
        await uow.commit()


def _uow() -> MemoryUnitOfWorkFactory:
    factory = MemoryUnitOfWorkFactory()
    factory.set_platform(account_token_limit=1_000)
    return factory


def test_sin_consumo_da_cero_el_limite_y_cuando_se_renueva():
    with harness(uow_factory=_uow()) as h:
        log_in(h, "ana@example.com")
        body = h.client.get(PATH).json()

    assert body == {
        "percent_used": 0,
        "near_limit": False,
        "limit_reached": False,
        "period_end": RENEWAL,
        "used_tokens": 0,
        "limit_tokens": 1_000,
    }


def test_cuenta_como_el_limite_con_los_pesos_del_coste():
    with harness(uow_factory=_uow()) as h:
        tenant_id = log_in(h, "ana@example.com")
        # La salida pesa cinco veces la entrada (CostWeights): 330 + 5 × 100.
        asyncio.run(consume(h, tenant_id, TokenCount(input_tokens=330, output_tokens=100)))
        body = h.client.get(PATH).json()

    assert (body["used_tokens"], body["percent_used"]) == (830, 83)
    assert (body["near_limit"], body["limit_reached"]) == (True, False)


def test_al_llegar_al_limite_lo_dice():
    with harness(uow_factory=_uow()) as h:
        tenant_id = log_in(h, "ana@example.com")
        asyncio.run(consume(h, tenant_id, TokenCount(input_tokens=1_100)))
        body = h.client.get(PATH).json()

    assert (body["percent_used"], body["limit_reached"]) == (110, True)


@pytest.mark.req("RF-CF-04")
def test_la_cuenta_y_su_demostracion_ensenan_el_mismo_consumo():
    with harness(uow_factory=_uow()) as h:
        tenant_id = log_in(h, "ana@example.com")
        asyncio.run(consume(h, tenant_id, TokenCount(input_tokens=200)))
        demo_id = enter_demo(h, tenant_id)
        asyncio.run(consume(h, demo_id, TokenCount(input_tokens=50)))
        inside = h.client.get(PATH).json()
        h.put("/api/auth/space", {"space": "own"})
        outside = h.client.get(PATH).json()

    assert inside == outside
    assert inside["used_tokens"] == 250


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_no_cuenta_lo_que_gasta_otra_cuenta():
    with harness(uow_factory=_uow()) as h:
        other = log_in(h, "otra@example.com")
        asyncio.run(consume(h, other, TokenCount(input_tokens=900)))
        switch_to(h, "ana@example.com")
        body = h.client.get(PATH).json()

    assert body["used_tokens"] == 0


def test_sin_sesion_responde_401():
    with harness() as h:
        response = h.client.get(PATH)

    assert response.status_code == 401
    assert response.json()["type"] == "/problemas/no-autenticado"
