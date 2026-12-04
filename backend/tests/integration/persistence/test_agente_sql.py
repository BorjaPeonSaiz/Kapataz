"""Tablas del agente y uso global de IA en PostgreSQL (migración 0017).

- ``pending_actions``: contenido inmutable, huella atada al contenido,
  caducidad de 30 minutos como mucho y una sola ejecución, también por SQL
  directo (ADR-018, RN-04).
- ``agent_steps``: ningún texto libre en la traza (ADR-030, RF-CO-07).
- ``global_ai_usage``: el rol de la app obtiene el total de todas las cuentas
  y nada más (ADR-028, ADR-024).
"""

import asyncio
import hashlib
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.ai_usage.model import usage_month_start
from kapataz.domain.assistant.tools import TOOL_CATALOG, TRACEABLE_STRING, ToolName
from tests.assistant_support import (
    INSERT_PENDING_ACTION,
    INSERT_STEP,
    add_agent_rows,
    pending_action_params,
    propose,
)
from tests.billing_support import SEED_AT, create_account
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.integration.persistence.sql_support import attempt, run_transaction

MADRID = ZoneInfo("Europe/Madrid")


@pytest.fixture
def agent(app_factory, database):
    tenant_id = asyncio.run(create_account(app_factory))
    return tenant_id, add_agent_rows(database, tenant_id)


def _set_status(
    status: str, *, resolved=None, executed=None, where: str = ""
) -> tuple[str, dict[str, object]]:
    columns = ["status = :status"]
    params: dict[str, object] = {"status": status}
    if resolved is not None:
        columns.append("resolved_at = :resolved")
        params["resolved"] = resolved
    if executed is not None:
        columns.append("executed_at = :executed")
        params["executed"] = executed
    return (
        f"UPDATE pending_actions SET {', '.join(columns)} WHERE id = :id {where}",
        params,
    )


def _with_id(statement, action_id):
    sql, params = statement
    return sql, {**params, "id": action_id}


# ------------------------------------------------------------ pending_actions


@pytest.mark.req("RN-04")
@pytest.mark.owasp("LLM06")
def test_llm06_una_accion_pendiente_se_ejecuta_una_sola_vez_en_la_base_de_datos(agent, database):
    tenant_id, rows = agent
    action_id = rows.pending_action_id
    confirmed_at = SEED_AT + timedelta(minutes=5)
    run_transaction(
        database,
        APP_ROLE,
        [_with_id(_set_status("confirmed", resolved=confirmed_at), action_id)],
        tenant_id=tenant_id,
    )
    executed = _set_status(
        "executed", executed=confirmed_at + timedelta(seconds=1), where="AND status = 'confirmed'"
    )
    # Dos ejecutores a la vez: el segundo ya no encuentra la confirmada.
    first = run_sql(
        database,
        APP_ROLE,
        executed[0] + " RETURNING id",
        {**executed[1], "id": action_id},
        tenant_id=tenant_id,
    )
    second = run_sql(
        database,
        APP_ROLE,
        executed[0] + " RETURNING id",
        {**executed[1], "id": action_id},
        tenant_id=tenant_id,
    )
    assert first == [(action_id,)]
    assert second == []

    # Ni volviendo a ejecutarla en su sitio, ni devolviéndola a pendiente.
    for statement in (
        _set_status("executed", executed=confirmed_at + timedelta(minutes=1)),
        _set_status("confirmed"),
        _set_status("pending"),
    ):
        rejection = attempt(
            database, OWNER_ROLE, [_with_id(statement, action_id)], tenant_id=tenant_id
        )
        assert rejection is not None
        assert rejection.sqlstate == "KZR04", rejection


@pytest.mark.req("RN-04")
@pytest.mark.owasp("A04")
@pytest.mark.parametrize(
    ("statement", "sqlstate"),
    [
        (_set_status("executed", resolved=SEED_AT, executed=SEED_AT), "KZR04"),
        (_set_status("expired", resolved=SEED_AT + timedelta(minutes=5)), "23514"),
        (_set_status("confirmed", resolved=SEED_AT + timedelta(minutes=31)), "23514"),
        (_set_status("pending", resolved=SEED_AT), "KZR04"),
    ],
    ids=["ejecutar-sin-confirmar", "caducar-a-tiempo", "confirmar-caducada", "pendiente-resuelta"],
)
def test_a04_los_estados_solo_avanzan_por_sus_transiciones(agent, database, statement, sqlstate):
    tenant_id, rows = agent
    rejection = attempt(
        database, APP_ROLE, [_with_id(statement, rows.pending_action_id)], tenant_id=tenant_id
    )
    assert rejection is not None
    assert rejection.sqlstate == sqlstate, rejection


@pytest.mark.req("RN-04")
@pytest.mark.owasp("A04")
@pytest.mark.parametrize(
    "change",
    [
        'payload = \'{"importe":"9999.00"}\'',
        "user_id = gen_random_uuid()",
        "expires_at = expires_at + interval '1 minute'",
        "signature = repeat('0', 64)",
        "agent_run_id = gen_random_uuid()",
    ],
    ids=["contenido", "usuario", "caducidad", "firma", "turno"],
)
def test_a04_el_contenido_de_una_accion_pendiente_no_cambia(agent, database, change):
    tenant_id, rows = agent
    statement = (
        f"UPDATE pending_actions SET {change} WHERE id = :id",
        {"id": rows.pending_action_id},
    )
    # La app no tiene permiso para esas columnas…
    denied = attempt(database, APP_ROLE, [statement], tenant_id=tenant_id)
    assert denied is not None
    assert denied.sqlstate == "42501", denied
    # …y el trigger también para al propietario.
    rejection = attempt(database, OWNER_ROLE, [statement])
    assert rejection is not None
    assert rejection.sqlstate == "KZR04", rejection
    assert rejection.message.startswith("RN-04:")


@pytest.mark.req("RN-04")
@pytest.mark.owasp("A04")
def test_a04_la_huella_es_la_del_contenido_y_la_caducidad_no_pasa_de_30_minutos(agent, database):
    tenant_id, rows = agent
    action = propose(tenant_id, rows.user_id, rows.conversation_id, None)
    params = pending_action_params(action)
    cases = {
        "ck_pending_actions_content_hash": {**params, "content_hash": "b" * 64},
        "ck_pending_actions_expires_at": {
            **params,
            "expires_at": action.created_at + timedelta(minutes=31),
        },
        "ck_pending_actions_tool": {**params, "tool": "listar_facturas"},
        "ck_pending_actions_payload": {
            **params,
            "payload": "[]",
            "content_hash": hashlib.sha256(b"[]").hexdigest(),
        },
    }
    for constraint, case in cases.items():
        rejection = attempt(
            database, APP_ROLE, [(INSERT_PENDING_ACTION, case)], tenant_id=tenant_id
        )
        assert rejection is not None
        assert constraint in rejection.message, (constraint, rejection)
    # La del dominio entra tal cual.
    assert attempt(database, APP_ROLE, [(INSERT_PENDING_ACTION, params)], tenant_id=tenant_id) is (
        None
    )


@pytest.mark.req("RN-04")
def test_la_app_no_borra_acciones_pendientes_ni_trazas(database):
    rows = run_sql(
        database,
        APP_ROLE,
        "SELECT t, has_table_privilege(current_user, t, 'DELETE'), "
        "has_table_privilege(current_user, t, 'UPDATE') "
        "FROM unnest(ARRAY['pending_actions', 'agent_runs', 'agent_steps']) t",
    )
    assert rows == [
        ("pending_actions", False, False),
        ("agent_runs", False, False),
        ("agent_steps", False, False),
    ]


# ---------------------------------------------------------------- agent_steps


def _step(tenant_id, run_id, *, parameters, tool="total_facturado", allowed=True, valid=True):
    return (
        INSERT_STEP,
        {
            "id": uuid4(),
            "tenant": tenant_id,
            "run": run_id,
            "position": 50,
            "tool": tool,
            "allowed": allowed,
            "valid": valid,
            "parameters": json.dumps(parameters),
            "row_count": None,
            "at": SEED_AT,
        },
    )


@pytest.mark.req("RF-CO-07")
@pytest.mark.owasp("LLM02")
@pytest.mark.parametrize(
    ("kwargs", "constraint"),
    [
        ({"parameters": {"texto": "Marta López"}}, "ck_agent_steps_parameters"),
        ({"parameters": {"agrupar_por": "Mes"}}, "ck_agent_steps_parameters"),
        ({"parameters": {"filtros": {"cliente": "x"}}}, "ck_agent_steps_parameters"),
        ({"parameters": {"ids": ["a"]}}, "ck_agent_steps_parameters"),
        ({"parameters": {"Cliente": 1}}, "ck_agent_steps_parameters"),
        ({"parameters": {"limite": 5}, "valid": False}, "ck_agent_steps_parameters"),
        ({"parameters": {}, "tool": "marta_lopez"}, "ck_agent_steps_tool"),
        ({"parameters": {}, "tool": "desconocida", "valid": None}, "ck_agent_steps_outcome"),
        ({"parameters": {}, "allowed": False}, "ck_agent_steps_outcome"),
    ],
    ids=[
        "texto-libre",
        "mayusculas",
        "objeto-anidado",
        "lista",
        "clave-rara",
        "invalida-con-parametros",
        "herramienta-inventada",
        "desconocida-permitida",
        "no-permitida-validada",
    ],
)
def test_llm02_la_traza_no_admite_texto_libre(agent, database, kwargs, constraint):
    tenant_id, rows = agent
    rejection = attempt(
        database, APP_ROLE, [_step(tenant_id, rows.agent_run_id, **kwargs)], tenant_id=tenant_id
    )
    assert rejection is not None
    assert constraint in rejection.message, rejection


_CANDIDATES = [
    "mes",
    "trimestre_anterior",
    "2026-01-31",
    "8f0c1f8e-6b8a-4a9e-9d7e-2b8f3f0a1c55",
    "8F0C1F8E-6B8A-4A9E-9D7E-2B8F3F0A1C55",
    "1250.00",
    "-3.5",
    "1250,00",
    "Marta",
    "marta lópez",
    "año",
    "a" * 33,
    "",
    "mes\n",
    "_mes",
    "12345678901234",
]


@pytest.mark.req("RF-CO-07")
@pytest.mark.owasp("LLM02")
@pytest.mark.parametrize("value", _CANDIDATES)
def test_llm02_la_base_de_datos_y_el_dominio_admiten_las_mismas_cadenas(agent, database, value):
    tenant_id, rows = agent
    domain_accepts = TRACEABLE_STRING.fullmatch(value) is not None
    rejection = attempt(
        database,
        APP_ROLE,
        [_step(tenant_id, rows.agent_run_id, parameters={"agrupar_por": value})],
        tenant_id=tenant_id,
    )
    assert (rejection is None) == domain_accepts, (value, rejection)
    assert "agrupar_por" in TOOL_CATALOG[ToolName.TOTAL_INVOICED].traced_parameters


# ------------------------------------------------------------ uso global de IA

_INSERT_TENANT = (
    "INSERT INTO tenants (id, name, kind, created_at) VALUES (:id, NULL, 'standard', :at)"
)
_INSERT_USAGE = (
    "INSERT INTO ai_usage (id, tenant_id, route, status, model, reserved_tokens, input_tokens, "
    "output_tokens, cache_creation_input_tokens, cache_read_input_tokens, started_at, "
    "finished_at) VALUES (gen_random_uuid(), :tenant, 'chat', :status, :model, :reserved, "
    ":input, :output, :cache_write, :cache_read, :at, :finished)"
)
# Un mes que ninguna otra prueba usa: la función suma todas las cuentas.
_MONTH = usage_month_start(datetime(2040, 3, 15, 12, tzinfo=UTC), MADRID)


def _usage(tenant, at, *, status="completed", reserved=0, tokens=(0, 0, 0, 0)):
    finished = None if status == "pending" else at
    model = None if status == "pending" else "claude-opus-5-5"
    params = dict(
        zip(("input", "output", "cache_write", "cache_read"), tokens, strict=True),
        tenant=tenant,
        status=status,
        model=model,
        reserved=reserved,
        at=at,
        finished=finished,
    )
    return _INSERT_USAGE, params


def _global(database, period_start, pending_since):
    return run_sql(
        database,
        APP_ROLE,
        "SELECT * FROM public.global_ai_usage(:start, :pending)",
        {"start": period_start, "pending": pending_since},
    )


@pytest.mark.req("RF-SA-03")
@pytest.mark.req("RNF-13")
@pytest.mark.owasp("LLM10")
@pytest.mark.owasp("A01")
def test_llm10_el_tope_global_suma_todas_las_cuentas_sin_ver_sus_filas(database):
    first, second = TenantId(uuid4()), TenantId(uuid4())
    in_month = _MONTH + timedelta(days=3)
    run_transaction(
        database,
        OWNER_ROLE,
        [
            (_INSERT_TENANT, {"id": first, "at": SEED_AT}),
            (_INSERT_TENANT, {"id": second, "at": SEED_AT}),
            _usage(first, in_month, tokens=(1000, 200, 30, 4)),
            _usage(second, in_month + timedelta(hours=1), tokens=(500, 100, 0, 6)),
            # Del mes anterior: no cuenta.
            _usage(second, _MONTH - timedelta(seconds=1), tokens=(9999, 9999, 9999, 9999)),
            # En curso: reserva si es reciente.
            _usage(first, in_month + timedelta(hours=2), status="pending", reserved=8000),
            _usage(second, in_month - timedelta(hours=2), status="pending", reserved=777),
        ],
    )

    totals = _global(database, _MONTH, in_month)
    assert totals == [(1500, 300, 30, 10, 8000)]

    # Sin cuenta fijada, la app no ve ninguna fila; con una cuenta, solo las suyas.
    assert run_sql(database, APP_ROLE, "SELECT count(*) FROM ai_usage") == [(0,)]
    own = run_sql(
        database,
        APP_ROLE,
        "SELECT count(*), count(*) FILTER (WHERE tenant_id <> :t) FROM ai_usage",
        {"t": first},
        tenant_id=first,
    )
    assert own == [(2, 0)]


@pytest.mark.req("RF-SA-03")
@pytest.mark.owasp("LLM10")
@pytest.mark.parametrize(
    "period_start",
    [
        _MONTH + timedelta(days=14),
        # Medianoche UTC del día 1 no es el inicio del mes en España.
        datetime(2040, 3, 1, tzinfo=UTC),
        _MONTH + timedelta(microseconds=1),
        None,
    ],
    ids=["mitad-de-mes", "utc", "un-microsegundo", "nulo"],
)
def test_llm10_el_tope_global_no_sirve_para_mirar_ventanas_cortas(database, period_start):
    rejection = attempt(
        database,
        APP_ROLE,
        [
            (
                "SELECT * FROM public.global_ai_usage(:start, :pending)",
                {"start": period_start, "pending": _MONTH},
            )
        ],
    )
    assert rejection is not None
    assert rejection.sqlstate == "KZU28", rejection


@pytest.mark.req("RNF-13")
@pytest.mark.owasp("A01")
def test_a01_la_funcion_del_tope_global_es_acotada(database):
    signature = "public.global_ai_usage(timestamp with time zone, timestamp with time zone)"
    [row] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT p.prosecdef, p.proconfig, pg_get_userbyid(p.proowner), "
        "pg_get_function_result(p.oid), "
        "has_function_privilege('public', p.oid, 'EXECUTE'), "
        "has_function_privilege(:app, p.oid, 'EXECUTE') "
        "FROM pg_proc p WHERE p.oid = CAST(:f AS regprocedure)",
        {"f": signature, "app": APP_ROLE},
    )
    security_definer, config, owner, result, public_execute, app_execute = row
    assert security_definer
    assert config == ["search_path=pg_catalog, pg_temp"]
    assert owner == OWNER_ROLE
    # Una fila de sumas: ni cuentas ni identificadores.
    assert result == (
        "TABLE(input_tokens bigint, output_tokens bigint, cache_creation_input_tokens bigint, "
        "cache_read_input_tokens bigint, reserved_tokens bigint)"
    )
    assert "tenant" not in result
    assert not public_execute
    assert app_execute

    # La app no puede cambiarla para que devuelva otra cosa.
    for statement in (
        f"ALTER FUNCTION {signature} SECURITY INVOKER",
        (
            "CREATE OR REPLACE FUNCTION public.global_ai_usage(timestamptz, timestamptz) "
            "RETURNS TABLE (input_tokens bigint, output_tokens bigint, "
            "cache_creation_input_tokens bigint, cache_read_input_tokens bigint, "
            "reserved_tokens bigint) LANGUAGE sql AS 'SELECT 0::bigint, 0, 0, 0, 0'"
        ),
    ):
        rejection = attempt(database, APP_ROLE, [(statement, {})])
        assert rejection is not None, statement
        assert rejection.sqlstate == "42501", (statement, rejection)
