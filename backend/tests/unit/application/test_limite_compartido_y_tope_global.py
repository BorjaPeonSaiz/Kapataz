"""Límite compartido con el espacio de demostración y tope global de la plataforma (ADR-028).

- El espacio de demostración no tiene límite propio: cuenta contra el de su
  cuenta padre, y lo que gasta la cuenta también le cuenta al espacio.
- El tope global suma todas las cuentas; alcanzado, ninguna llama al modelo
  (``GlobalLimitReachedError``). El uso del mes de la cuenta no lo toma por su
  límite (``limit_reached`` falso): el chat dice «no disponible» (Borja,
  08/12/2026).

Con la unidad de trabajo en memoria, que hace de RLS con la cuenta fijada.
"""

import asyncio
from datetime import datetime
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest

from kapataz.application.ai_usage.metering import (
    GLOBAL_LIMIT_REACHED_MESSAGE,
    LIMIT_REACHED_MESSAGE,
)
from kapataz.application.ai_usage.monthly_usage import MonthlyUsageReader
from kapataz.application.ports.ai_usage import AiUsageEntry, AiUsageStatus
from kapataz.application.ports.structured_llm import (
    GlobalLimitReachedError,
    LlmLimitReachedError,
    LlmRoute,
)
from kapataz.domain.accounts.model import Tenant, TenantId, TenantKind, demo_tenant_id
from kapataz.domain.ai_usage.model import TokenCount
from kapataz.infrastructure.clock import FrozenClock
from tests.ai_usage_support import NOW, CountingLlm, classification_request, meter, policy
from tests.fakes.memory_uow import AiUsageRecord, MemoryUnitOfWorkFactory

pytestmark = [pytest.mark.req("RF-UC-01"), pytest.mark.owasp("LLM10")]


def _accounts(factory: MemoryUnitOfWorkFactory) -> tuple[TenantId, TenantId]:
    parent = Tenant(
        id=TenantId(uuid4()),
        name=None,
        kind=TenantKind.STANDARD,
        parent_tenant_id=None,
        created_at=NOW,
    )
    demo = Tenant.demo_of(parent, NOW)
    factory.state.tenants[parent.id] = parent
    factory.state.tenants[demo.id] = demo
    return parent.id, demo.id


def _spend(factory: MemoryUnitOfWorkFactory, tenant_id: UUID, input_tokens: int) -> None:
    entry = AiUsageEntry(
        id=uuid4(),
        tenant_id=TenantId(tenant_id),
        route=LlmRoute.CHAT,
        source_document_id=None,
        reserved_tokens=0,
        started_at=NOW,
    )
    factory.state.ai_usage[entry.id] = AiUsageRecord(
        entry,
        status=AiUsageStatus.COMPLETED,
        model="fake-llm",
        tokens=TokenCount(input_tokens=input_tokens),
        finished_at=NOW,
    )


def _ask(factory, tenant_id, *, limit=10_000, global_limit=None) -> CountingLlm:
    llm = CountingLlm()
    metered = meter(factory, limit, global_limit=global_limit).bind(llm, tenant_id)
    asyncio.run(metered.generate(classification_request()))
    return llm


def _status(factory, tenant_id, *, limit=10_000, global_limit=None):
    reader = MonthlyUsageReader(factory, FrozenClock(NOW), policy(limit, global_limit=global_limit))
    return asyncio.run(reader.status(tenant_id))


@pytest.mark.req("RF-UC-02")
@pytest.mark.req("RF-CF-04")
def test_el_espacio_de_demostracion_cuenta_contra_el_limite_de_su_cuenta():
    factory = MemoryUnitOfWorkFactory()
    parent, demo = _accounts(factory)
    _spend(factory, parent, 10_000)

    with pytest.raises(LlmLimitReachedError, match=LIMIT_REACHED_MESSAGE):
        _ask(factory, demo)

    assert _status(factory, demo).limit_reached


@pytest.mark.req("RF-UC-02")
@pytest.mark.req("RF-CF-04")
def test_lo_que_gasta_el_espacio_tambien_le_cuenta_a_la_cuenta():
    factory = MemoryUnitOfWorkFactory()
    parent, demo = _accounts(factory)
    _spend(factory, demo, 6_000)
    _spend(factory, parent, 4_000)

    with pytest.raises(LlmLimitReachedError):
        _ask(factory, parent)

    status = _status(factory, parent)
    assert status.percent_used == 100
    assert status.limit_reached


@pytest.mark.req("RF-CF-04")
def test_cuenta_y_espacio_ven_el_mismo_porcentaje_y_se_bloquea_la_fila_de_la_cuenta():
    factory = MemoryUnitOfWorkFactory()
    parent, demo = _accounts(factory)
    _spend(factory, demo, 2_000)
    _spend(factory, parent, 1_000)

    assert _status(factory, parent).percent_used == _status(factory, demo).percent_used == 30
    _ask(factory, demo)

    # El espacio bloquea la fila de su cuenta padre: los dos se esperan entre sí.
    assert factory.lock_log == [f"ai_usage:{parent}"]
    # La petición queda en la cuenta que la hizo.
    [row] = [r for r in factory.state.ai_usage.values() if r.entry.reserved_tokens]
    assert row.entry.tenant_id == demo


def test_una_cuenta_sin_espacio_solo_suma_lo_suyo():
    factory = MemoryUnitOfWorkFactory()
    parent, _ = _accounts(factory)
    other = TenantId(uuid4())
    _spend(factory, other, 9_000)
    _spend(factory, demo_tenant_id(other), 0)

    assert _status(factory, parent).percent_used == 0
    _ask(factory, parent)


@pytest.mark.req("RF-UC-02")
def test_con_el_tope_global_alcanzado_ninguna_cuenta_llama_al_modelo():
    factory = MemoryUnitOfWorkFactory()
    parent, _ = _accounts(factory)
    _spend(factory, uuid4(), 30_000)
    _spend(factory, uuid4(), 20_000)

    with pytest.raises(GlobalLimitReachedError, match=GLOBAL_LIMIT_REACHED_MESSAGE) as raised:
        _ask(factory, parent, global_limit=50_000)

    assert raised.value.period_end == datetime(2026, 12, 1, tzinfo=ZoneInfo("Europe/Madrid"))
    status = _status(factory, parent, global_limit=50_000)
    # La IA está pausada para todos, pero la cuenta no ha gastado su límite:
    # el uso del mes no lo dice como límite alcanzado.
    assert status.percent_used == 0
    assert not status.limit_reached
    assert not status.near_limit


def test_por_debajo_del_tope_global_la_cuenta_sigue():
    factory = MemoryUnitOfWorkFactory()
    parent, _ = _accounts(factory)
    _spend(factory, uuid4(), 30_000)

    llm = _ask(factory, parent, global_limit=50_000)

    assert len(llm.requests) == 1
    assert not _status(factory, parent, global_limit=50_000).limit_reached


@pytest.mark.req("RF-UC-02")
def test_el_tope_global_cuenta_lo_reservado_por_las_peticiones_en_curso():
    factory = MemoryUnitOfWorkFactory()
    parent, _ = _accounts(factory)
    pending = AiUsageEntry(
        id=uuid4(),
        tenant_id=TenantId(uuid4()),
        route=LlmRoute.EXTRACTION,
        source_document_id=None,
        reserved_tokens=50_000,
        started_at=NOW,
    )
    factory.state.ai_usage[pending.id] = AiUsageRecord(pending)

    with pytest.raises(GlobalLimitReachedError, match=GLOBAL_LIMIT_REACHED_MESSAGE):
        _ask(factory, parent, global_limit=50_000)
    assert not _status(factory, parent, global_limit=50_000).limit_reached


def test_el_limite_de_la_cuenta_se_comprueba_antes_que_el_tope_global():
    factory = MemoryUnitOfWorkFactory()
    parent, _ = _accounts(factory)
    _spend(factory, parent, 10_000)

    with pytest.raises(LlmLimitReachedError, match=LIMIT_REACHED_MESSAGE) as raised:
        _ask(factory, parent, global_limit=10_000)
    assert not isinstance(raised.value, GlobalLimitReachedError)
