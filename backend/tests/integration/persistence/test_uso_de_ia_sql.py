"""Uso de IA contra PostgreSQL: registro, límite, aislamiento y concurrencia (ADR-028).

Con el rol de la app (sin BYPASSRLS) y el decorador real (``AiUsageMeter``)
alrededor del doble del modelo. El recorrido del catálogo
(``test_rls_facturacion.py``) ya comprueba RLS, la política y la clave
foránea compuesta de ``ai_usage``.
"""

import asyncio
from uuid import uuid4

import pytest
from sqlalchemy.exc import DBAPIError

from kapataz.application.ports.structured_llm import LlmLimitReachedError, LlmUsage
from kapataz.domain.documents.extraction import DocumentKind
from tests.ai_usage_support import NOW, RESERVED_TOKENS, CountingLlm, classification_request, meter
from tests.billing_support import add_customer, create_account
from tests.documents_support import add_approved
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql

pytestmark = [pytest.mark.req("RF-UC-01"), pytest.mark.owasp("LLM10")]

# Ni texto del documento, ni del prompt, ni de la respuesta: solo esto.
AI_USAGE_COLUMNS = {
    "id",
    "tenant_id",
    "source_document_id",
    "agent_run_id",
    "route",
    "status",
    "model",
    "reserved_tokens",
    "input_tokens",
    "output_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
    "started_at",
    "finished_at",
}


def _rows(database, tenant_id):
    return run_sql(
        database,
        APP_ROLE,
        "SELECT route, status, model, reserved_tokens, input_tokens, output_tokens, "
        "cache_creation_input_tokens, cache_read_input_tokens, source_document_id, "
        "started_at, finished_at FROM ai_usage ORDER BY started_at, id",
        tenant_id=tenant_id,
    )


def _spend(factory, tenant_id, tokens: int) -> None:
    """Una petición cerrada de ``tokens`` de entrada, por el camino real."""
    llm = CountingLlm(usage=LlmUsage(input_tokens=tokens, output_tokens=0))
    asyncio.run(meter(factory).bind(llm, tenant_id).generate(classification_request()))


@pytest.mark.req("RN-11")
def test_cada_peticion_queda_registrada_sin_nada_del_contenido(app_factory, database):
    tenant_id = asyncio.run(create_account(app_factory))
    customer_id = asyncio.run(add_customer(app_factory, tenant_id))
    document, _ = asyncio.run(add_approved(app_factory, tenant_id, customer_id, DocumentKind.QUOTE))
    llm = CountingLlm()

    asyncio.run(
        meter(app_factory)
        .bind(llm, tenant_id, document_id=document.id)
        .generate(classification_request())
    )

    [row] = _rows(database, tenant_id)
    assert row == (
        "clasificacion",
        "completed",
        "fake-llm",
        RESERVED_TOKENS,
        1_200,
        300,
        40,
        60,
        document.id,
        NOW,
        NOW,
    )
    columns = run_sql(
        database,
        OWNER_ROLE,
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = 'ai_usage'",
    )
    assert {name for (name,) in columns} == AI_USAGE_COLUMNS


@pytest.mark.req("RF-UC-02")
def test_con_el_limite_agotado_no_se_llama_ni_se_registra_nada(app_factory, database):
    tenant_id = asyncio.run(create_account(app_factory))
    _spend(app_factory, tenant_id, 10_000)
    llm = CountingLlm()

    with pytest.raises(LlmLimitReachedError):
        asyncio.run(
            meter(app_factory, limit=10_000).bind(llm, tenant_id).generate(classification_request())
        )

    assert llm.requests == []
    assert len(_rows(database, tenant_id)) == 1


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_el_uso_y_el_limite_son_de_cada_cuenta(app_factory, database):
    spent = asyncio.run(create_account(app_factory))
    other = asyncio.run(create_account(app_factory))
    _spend(app_factory, spent, 10_000)
    llm = CountingLlm()

    # La cuenta con el límite agotado no frena a la otra…
    asyncio.run(
        meter(app_factory, limit=10_000).bind(llm, other).generate(classification_request())
    )
    assert len(llm.requests) == 1
    # …ni la otra ve sus filas, aunque las pida por su cuenta.
    visible = run_sql(
        database,
        APP_ROLE,
        "SELECT count(*) FROM ai_usage WHERE tenant_id = :spent",
        {"spent": spent},
        tenant_id=other,
    )
    assert visible == [(0,)]
    assert len(_rows(database, other)) == 1
    # Y no puede apuntar uso en ella (WITH CHECK).
    with pytest.raises(DBAPIError, match="row-level security"):
        run_sql(
            database,
            APP_ROLE,
            "INSERT INTO ai_usage (id, tenant_id, route, status, reserved_tokens, started_at) "
            "VALUES (:id, :spent, 'chat', 'pending', 0, now())",
            {"id": uuid4(), "spent": spent},
            tenant_id=other,
        )


@pytest.mark.req("RF-UC-02")
@pytest.mark.parametrize("tasks", [2, 5])
def test_dos_tareas_de_la_misma_cuenta_cerca_del_limite_no_pasan_las_dos(
    app_factory, database, tasks
):
    # 9.000 consumidos de 10.000: cabe una petición más, que reserva su entrada
    # estimada y 4.000 de salida. Las demás, a la vez, encuentran la reserva y
    # no llaman.
    tenant_id = asyncio.run(create_account(app_factory))
    _spend(app_factory, tenant_id, 9_000)
    llm = CountingLlm(delay_seconds=0.3)
    metered = meter(app_factory, limit=10_000).bind(llm, tenant_id)

    async def together():
        return await asyncio.gather(
            *(metered.generate(classification_request()) for _ in range(tasks)),
            return_exceptions=True,
        )

    results = asyncio.run(together())

    limited = [result for result in results if isinstance(result, LlmLimitReachedError)]
    assert len(llm.requests) == 1
    assert len(limited) == tasks - 1
    statuses = sorted(status for _, status, *_ in _rows(database, tenant_id))
    assert statuses == ["completed", "completed"]


def test_una_cuenta_comprobando_su_limite_no_hace_esperar_a_otra(app_factory):
    first = asyncio.run(create_account(app_factory))
    second = asyncio.run(create_account(app_factory))
    llm = CountingLlm()

    async def while_first_is_locked():
        async with app_factory() as uow:
            await uow.set_tenant(first)
            await uow.ai_usage.lock_account()
            # Con el uso de la primera bloqueado, la segunda pasa sin esperar.
            await asyncio.wait_for(
                meter(app_factory).bind(llm, second).generate(classification_request()), 10
            )

    asyncio.run(while_first_is_locked())
    assert len(llm.requests) == 1


@pytest.mark.owasp("A01")
def test_la_app_no_borra_el_uso_ni_cambia_lo_que_identifica_una_peticion(app_factory, database):
    tenant_id = asyncio.run(create_account(app_factory))
    _spend(app_factory, tenant_id, 500)

    for statement in (
        "DELETE FROM ai_usage",
        "TRUNCATE ai_usage",
        "UPDATE ai_usage SET reserved_tokens = 0",
        "UPDATE ai_usage SET started_at = now()",
        "UPDATE ai_usage SET tenant_id = tenant_id",
        "UPDATE ai_usage SET source_document_id = NULL",
    ):
        with pytest.raises(DBAPIError, match="permission denied"):
            run_sql(database, APP_ROLE, statement, tenant_id=tenant_id)
    [row] = _rows(database, tenant_id)
    assert row[4] == 500
