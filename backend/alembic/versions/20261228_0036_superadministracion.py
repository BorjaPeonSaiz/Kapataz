"""Superadministración: rol, sesión, ajustes y cambios con rastro (Bloque 10, fase 5).

Revision ID: 0036_superadministracion
Revises: 0035_segundo_factor
Create Date: 2026-12-28

RF-SA-01 a RF-SA-08, RN-13, ADR-031:

- ``platform_admins`` y ``platform_sessions``: el superadministrador y su
  sesión, aparte de los usuarios y de sus sesiones. ``platform_allowed_emails``:
  quién puede registrarse con el registro cerrado. Globales, sin RLS (K16).
- ``platform_settings`` gana los modelos permitidos con sus precios, el modelo
  anterior, el último Opus visto, los límites de IA, los plazos, la apertura del
  registro y la dirección de soporte. ``tenants`` gana el límite propio de IA y
  el tipo ``courtesy``.
- **Todo cambio deja rastro (K8).** ``kapataz_app`` no escribe en
  ``platform_settings`` ni en ``platform_audit_events``. Cada cambio es una
  función ``platform_core_…``, que nadie puede ejecutar salvo el propietario, con
  dos entradas:

  - ``platform_…`` (``kapataz_app``): recibe el resumen del token de la sesión y
    resuelve ella el autor, si la sesión sigue vigente con la hora de la base de
    datos. Si no, ``KZP01``.
  - ``operator_…`` (``kapataz_operator``, K28): el autor es el servidor. Ese rol no
    tiene permiso sobre ninguna tabla.

- ``remove_second_factor`` deja de ser de ``kapataz_app``: la sustituye
  ``operator_remove_second_factor``, que además encola el aviso a su dueño.
- Las consultas de la zona (``platform_accounts``, ``platform_month_usage``,
  ``platform_account_counts``, ``platform_changes``) solo dan metadatos y sumas
  (RF-SA-05), y también piden la sesión.

Códigos de error: ``KZP01`` sesión no vigente, ``KZP02`` modelo no permitido,
``KZP03`` no hay modelo anterior, ``KZP04`` valor no válido, ``KZP05`` no existe,
``KZP06`` ese email ya está en uso, ``KZP07`` no tiene segundo factor.

El modelo que ya hubiera pasa a la lista permitida con los precios de los que
salen los pesos de ADR-028 (28/12/2026), que son los que se han usado hasta aquí.

Vuelta atrás: las cuentas de cortesía vuelven a ``standard``, que es como se
guardaban, y se pierden los superadministradores, los ajustes nuevos y los
cambios registrados que la 0035 no conoce.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0036_superadministracion"
down_revision: str | Sequence[str] | None = "0035_segundo_factor"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "kapataz_app"
OPERATOR_ROLE = "kapataz_operator"

_OLD_SCOPES = (
    "('login_ip', 'login_email', 'login_email_ip', 'login_device', 'second_factor',"
    " 'second_factor_alert', 'request_ip', 'register_email', 'recovery_email')"
)
_SCOPES = (
    "('login_ip', 'login_email', 'login_email_ip', 'login_device', 'second_factor',"
    " 'second_factor_alert', 'request_ip', 'register_email', 'recovery_email',"
    " 'platform_ip', 'platform_email', 'platform_email_ip', 'platform_code')"
)
_SCOPE_CHECK = "ck_auth_throttles_scope_known"
_ACTION_CHECK = "ck_platform_audit_events_action_known"
_ACTIONS = (
    "('second_factor_removed', 'setting_changed', 'model_activated', 'model_reverted',"
    " 'account_limit_changed', 'courtesy_account_created', 'email_allowed',"
    " 'email_disallowed', 'admin_created', 'admin_second_factor_renewed')"
)
_MODEL_FORMAT = "'^[a-z0-9][a-z0-9.-]{0,99}$'"

_HEAD = "SECURITY DEFINER SET search_path = pg_catalog, pg_temp"
_INNER = "SET search_path = pg_catalog, pg_temp"


def _tenants_check_hierarchy(condition: str) -> str:
    """El trigger de la 0004: cambia qué cuentas pueden tener demostración."""
    return f"""
CREATE OR REPLACE FUNCTION public.tenants_check_hierarchy()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    parent_kind text;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF NEW.id IS DISTINCT FROM OLD.id
            OR NEW.kind IS DISTINCT FROM OLD.kind
            OR NEW.parent_tenant_id IS DISTINCT FROM OLD.parent_tenant_id THEN
            RAISE EXCEPTION 'RF-CF-04: el id, el tipo y la cuenta padre de una cuenta no cambian.'
                USING ERRCODE = 'KZF14';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.kind = 'demo' THEN
        -- Con RLS: para la app, solo la cuenta fijada. Ajena o inexistente,
        -- el mismo error.
        SELECT t.kind INTO parent_kind FROM public.tenants t WHERE t.id = NEW.parent_tenant_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'RF-CF-04: la cuenta padre no existe o no es la cuenta fijada.'
                USING ERRCODE = 'KZF14';
        END IF;
        IF {condition} THEN
            RAISE EXCEPTION 'RF-CF-04: un espacio de demostración no tiene otro dentro.'
                USING ERRCODE = 'KZF14';
        END IF;
    END IF;
    RETURN NEW;
END;
$$"""


# ------------------------------------------------------------------ autor y registro

_SESSION_ADMIN = f"""
CREATE FUNCTION public.platform_session_admin(p_session text)
RETURNS uuid LANGUAGE plpgsql STABLE {_INNER} AS $$
DECLARE
    v_admin uuid;
BEGIN
    SELECT s.admin_id INTO v_admin FROM public.platform_sessions s
     WHERE s.token_hash = p_session
       AND now() < s.expires_at
       AND now() < s.last_seen_at + interval '30 minutes';
    IF NOT FOUND THEN
        RAISE EXCEPTION 'RF-SA-01: la sesión de plataforma no está vigente' USING ERRCODE = 'KZP01';
    END IF;
    RETURN v_admin;
END;
$$"""

_RECORD = f"""
CREATE FUNCTION public.platform_core_record(
    p_admin uuid, p_action text, p_setting text, p_subject uuid, p_old text, p_new text)
RETURNS void LANGUAGE sql {_INNER} AS $$
    INSERT INTO public.platform_audit_events
        (action, actor, admin_id, setting, subject_id, old_value, new_value)
    VALUES (p_action, CASE WHEN p_admin IS NULL THEN 'server' ELSE 'admin' END, p_admin,
            p_setting, p_subject, p_old, p_new)
$$"""

# ------------------------------------------------------------------ cambios

_CHANGE_SETTING = f"""
CREATE FUNCTION public.platform_core_change_setting(p_admin uuid, p_setting text, p_value text)
RETURNS boolean LANGUAGE plpgsql {_INNER} AS $$
DECLARE
    v_before public.platform_settings;
    v_after public.platform_settings;
    v_old text;
    v_new text;
BEGIN
    IF p_setting IS NULL OR p_setting NOT IN (
        'claude_model', 'effort_chat', 'effort_classification', 'effort_extraction',
        'ai_account_token_limit', 'ai_global_token_limit', 'grace_days', 'read_only_days',
        'registration_open', 'support_email') THEN
        RAISE EXCEPTION 'RF-SA-06: ese ajuste no existe' USING ERRCODE = 'KZP04';
    END IF;
    IF p_value IS NULL AND p_setting <> 'support_email' THEN
        RAISE EXCEPTION 'RF-SA-06: ese ajuste no puede quedar vacío' USING ERRCODE = 'KZP04';
    END IF;
    SELECT * INTO STRICT v_before FROM public.platform_settings WHERE id = 1 FOR UPDATE;
    IF p_setting = 'claude_model'
       AND (v_before.allowed_models -> p_value ->> 'allowed') IS DISTINCT FROM 'true' THEN
        RAISE EXCEPTION 'RF-SA-02: ese modelo no está permitido' USING ERRCODE = 'KZP02';
    END IF;
    BEGIN
        UPDATE public.platform_settings s SET
            claude_model = CASE WHEN p_setting = 'claude_model'
                THEN p_value ELSE s.claude_model END,
            previous_claude_model = CASE
                WHEN p_setting = 'claude_model' AND s.claude_model IS DISTINCT FROM p_value
                THEN s.claude_model ELSE s.previous_claude_model END,
            effort_chat = CASE WHEN p_setting = 'effort_chat'
                THEN p_value ELSE s.effort_chat END,
            effort_classification = CASE WHEN p_setting = 'effort_classification'
                THEN p_value ELSE s.effort_classification END,
            effort_extraction = CASE WHEN p_setting = 'effort_extraction'
                THEN p_value ELSE s.effort_extraction END,
            ai_account_token_limit = CASE WHEN p_setting = 'ai_account_token_limit'
                THEN p_value::bigint ELSE s.ai_account_token_limit END,
            ai_global_token_limit = CASE WHEN p_setting = 'ai_global_token_limit'
                THEN p_value::bigint ELSE s.ai_global_token_limit END,
            grace_days = CASE WHEN p_setting = 'grace_days'
                THEN p_value::smallint ELSE s.grace_days END,
            read_only_days = CASE WHEN p_setting = 'read_only_days'
                THEN p_value::smallint ELSE s.read_only_days END,
            registration_open = CASE WHEN p_setting = 'registration_open'
                THEN p_value::boolean ELSE s.registration_open END,
            support_email = CASE WHEN p_setting = 'support_email'
                THEN p_value ELSE s.support_email END
         WHERE s.id = 1 RETURNING s.* INTO v_after;
    EXCEPTION WHEN check_violation OR invalid_text_representation
                   OR numeric_value_out_of_range THEN
        RAISE EXCEPTION 'RF-SA-06: ese valor no es válido' USING ERRCODE = 'KZP04';
    END;
    v_old := to_jsonb(v_before) ->> p_setting;
    v_new := to_jsonb(v_after) ->> p_setting;
    IF v_old IS NOT DISTINCT FROM v_new THEN
        RETURN false;
    END IF;
    UPDATE public.platform_settings SET updated_at = now() WHERE id = 1;
    PERFORM public.platform_core_record(p_admin, 'setting_changed', p_setting, NULL, v_old, v_new);
    RETURN true;
END;
$$"""

_ACTIVATE_MODEL = f"""
CREATE FUNCTION public.platform_core_activate_model(
    p_admin uuid, p_model text, p_input text, p_output text,
    p_cache_creation text, p_cache_read text)
RETURNS void LANGUAGE plpgsql {_INNER} AS $$
DECLARE
    v_before public.platform_settings;
    v_price text;
BEGIN
    IF p_model IS NULL OR p_model !~ {_MODEL_FORMAT} THEN
        RAISE EXCEPTION 'RF-SA-02: ese nombre de modelo no es válido' USING ERRCODE = 'KZP04';
    END IF;
    FOREACH v_price IN ARRAY ARRAY[p_input, p_output, p_cache_creation, p_cache_read] LOOP
        IF v_price IS NULL OR v_price !~ '^[0-9]{{1,4}}([.][0-9]{{1,4}})?$'
           OR v_price::numeric <= 0 THEN
            RAISE EXCEPTION 'RF-SA-02: ese precio no es válido' USING ERRCODE = 'KZP04';
        END IF;
    END LOOP;
    SELECT * INTO STRICT v_before FROM public.platform_settings WHERE id = 1 FOR UPDATE;
    UPDATE public.platform_settings SET
        allowed_models = allowed_models || jsonb_build_object(p_model, jsonb_build_object(
            'input', p_input, 'output', p_output, 'cache_creation', p_cache_creation,
            'cache_read', p_cache_read, 'allowed', true)),
        previous_claude_model = CASE WHEN claude_model IS DISTINCT FROM p_model
            THEN claude_model ELSE previous_claude_model END,
        claude_model = p_model,
        updated_at = now()
     WHERE id = 1;
    PERFORM public.platform_core_record(
        p_admin, 'model_activated', 'claude_model', NULL, v_before.claude_model,
        format('%s (entrada %s, salida %s, escritura de caché %s, lectura de caché %s)',
               p_model, p_input, p_output, p_cache_creation, p_cache_read));
END;
$$"""

_REVERT_MODEL = f"""
CREATE FUNCTION public.platform_core_revert_model(p_admin uuid)
RETURNS void LANGUAGE plpgsql {_INNER} AS $$
DECLARE
    v_before public.platform_settings;
BEGIN
    SELECT * INTO STRICT v_before FROM public.platform_settings WHERE id = 1 FOR UPDATE;
    IF v_before.previous_claude_model IS NULL THEN
        RAISE EXCEPTION 'RF-SA-02: no hay un modelo anterior' USING ERRCODE = 'KZP03';
    END IF;
    -- El que se deja sale de la lista, pero conserva sus precios: su gasto se sigue calculando.
    UPDATE public.platform_settings SET
        allowed_models = jsonb_set(
            allowed_models, ARRAY[claude_model, 'allowed'], 'false'::jsonb, false),
        claude_model = previous_claude_model,
        previous_claude_model = NULL,
        updated_at = now()
     WHERE id = 1;
    PERFORM public.platform_core_record(
        p_admin, 'model_reverted', 'claude_model', NULL,
        v_before.claude_model, v_before.previous_claude_model);
END;
$$"""

_CHANGE_ACCOUNT_LIMIT = f"""
CREATE FUNCTION public.platform_core_change_account_limit(
    p_admin uuid, p_tenant uuid, p_limit bigint)
RETURNS boolean LANGUAGE plpgsql {_INNER} AS $$
DECLARE
    v_old bigint;
BEGIN
    IF p_limit <= 0 THEN
        RAISE EXCEPTION 'RF-SA-03: el límite tiene que ser positivo' USING ERRCODE = 'KZP04';
    END IF;
    SELECT t.ai_token_limit INTO v_old FROM public.tenants t
     WHERE t.id = p_tenant AND t.kind <> 'demo' FOR NO KEY UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'RF-SA-03: esa cuenta no existe' USING ERRCODE = 'KZP05';
    END IF;
    IF v_old IS NOT DISTINCT FROM p_limit THEN
        RETURN false;
    END IF;
    UPDATE public.tenants SET ai_token_limit = p_limit WHERE id = p_tenant;
    PERFORM public.platform_core_record(
        p_admin, 'account_limit_changed', NULL, p_tenant, v_old::text, p_limit::text);
    RETURN true;
END;
$$"""

_CREATE_COURTESY = f"""
CREATE FUNCTION public.platform_core_create_courtesy_account(
    p_admin uuid, p_tenant uuid, p_user uuid, p_email text, p_password_hash text)
RETURNS void LANGUAGE plpgsql {_INNER} AS $$
BEGIN
    INSERT INTO public.tenants (id, name, kind, parent_tenant_id, created_at)
    VALUES (p_tenant, NULL, 'courtesy', NULL, now());
    BEGIN
        INSERT INTO public.users
            (id, tenant_id, email, password_hash, email_verified_at, created_at)
        VALUES (p_user, p_tenant, p_email, p_password_hash, now(), now());
    EXCEPTION WHEN unique_violation THEN
        RAISE EXCEPTION 'RF-SA-04: ese email ya tiene cuenta' USING ERRCODE = 'KZP06';
    END;
    PERFORM public.platform_core_record(
        p_admin, 'courtesy_account_created', NULL, p_tenant, NULL, NULL);
END;
$$"""

_ALLOW_EMAIL = f"""
CREATE FUNCTION public.platform_core_allow_email(p_admin uuid, p_id uuid, p_email text)
RETURNS uuid LANGUAGE plpgsql {_INNER} AS $$
DECLARE
    v_id uuid;
BEGIN
    INSERT INTO public.platform_allowed_emails (id, email) VALUES (p_id, p_email)
    ON CONFLICT (email) DO NOTHING RETURNING id INTO v_id;
    IF v_id IS NULL THEN
        SELECT e.id INTO v_id FROM public.platform_allowed_emails e WHERE e.email = p_email;
        RETURN v_id;
    END IF;
    -- El email no se escribe en el registro: solo el id de su fila (ADR-039).
    PERFORM public.platform_core_record(p_admin, 'email_allowed', NULL, v_id, NULL, NULL);
    RETURN v_id;
END;
$$"""

_DISALLOW_EMAIL = f"""
CREATE FUNCTION public.platform_core_disallow_email(p_admin uuid, p_id uuid)
RETURNS void LANGUAGE plpgsql {_INNER} AS $$
BEGIN
    DELETE FROM public.platform_allowed_emails WHERE id = p_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'RF-SA-07: ese email no está habilitado' USING ERRCODE = 'KZP05';
    END IF;
    PERFORM public.platform_core_record(p_admin, 'email_disallowed', NULL, p_id, NULL, NULL);
END;
$$"""

# Nombre, argumentos y lo que devuelve cada cambio. De aquí salen sus dos entradas.
_CHANGES: tuple[tuple[str, tuple[tuple[str, str], ...], str], ...] = (
    ("change_setting", (("p_setting", "text"), ("p_value", "text")), "boolean"),
    (
        "activate_model",
        (
            ("p_model", "text"),
            ("p_input", "text"),
            ("p_output", "text"),
            ("p_cache_creation", "text"),
            ("p_cache_read", "text"),
        ),
        "void",
    ),
    ("revert_model", (), "void"),
    ("change_account_limit", (("p_tenant", "uuid"), ("p_limit", "bigint")), "boolean"),
    (
        "create_courtesy_account",
        (
            ("p_tenant", "uuid"),
            ("p_user", "uuid"),
            ("p_email", "text"),
            ("p_password_hash", "text"),
        ),
        "void",
    ),
    ("allow_email", (("p_id", "uuid"), ("p_email", "text")), "uuid"),
    ("disallow_email", (("p_id", "uuid"),), "void"),
)


def _entry(
    role_prefix: str, name: str, arguments: Sequence[tuple[str, str]], returns: str
) -> tuple[str, str]:
    """La firma y el cuerpo de una entrada: resuelve el autor y llama al cambio."""
    if role_prefix == "platform":
        declared = (("p_session", "text"), *arguments)
        author = "public.platform_session_admin(p_session)"
    else:
        declared = tuple(arguments)
        author = "NULL::uuid"
    parameters = ", ".join(f"{argument} {kind}" for argument, kind in declared)
    passed = ", ".join([author, *(argument for argument, _ in arguments)])
    body = (
        f"CREATE FUNCTION public.{role_prefix}_{name}({parameters}) RETURNS {returns} "
        f"LANGUAGE sql {_HEAD} AS $$ SELECT public.platform_core_{name}({passed}) $$"
    )
    return f"{role_prefix}_{name}({', '.join(kind for _, kind in declared)})", body


# ------------------------------------------------------------------ solo el servidor

_CREATE_ADMIN = f"""
CREATE FUNCTION public.operator_create_admin(
    p_id uuid, p_email text, p_password_hash text, p_secret bytea, p_step bigint)
RETURNS void LANGUAGE plpgsql {_HEAD} AS $$
BEGIN
    BEGIN
        INSERT INTO public.platform_admins
            (id, email, password_hash, second_factor_secret, second_factor_last_step)
        VALUES (p_id, p_email, p_password_hash, p_secret, p_step);
    EXCEPTION WHEN unique_violation THEN
        RAISE EXCEPTION 'RF-SA-01: ya hay un superadministrador con ese email'
            USING ERRCODE = 'KZP06';
    END;
    PERFORM public.platform_core_record(NULL, 'admin_created', NULL, p_id, NULL, NULL);
END;
$$"""

_FIND_ADMIN = f"""
CREATE FUNCTION public.operator_find_admin(p_email text)
RETURNS uuid LANGUAGE sql STABLE {_HEAD} AS $$
    SELECT a.id FROM public.platform_admins a WHERE a.email = p_email
$$"""

_RENEW_ADMIN = f"""
CREATE FUNCTION public.operator_renew_admin(
    p_id uuid, p_password_hash text, p_secret bytea, p_step bigint)
RETURNS void LANGUAGE plpgsql {_HEAD} AS $$
BEGIN
    UPDATE public.platform_admins
       SET password_hash = coalesce(p_password_hash, password_hash),
           second_factor_secret = p_secret, second_factor_last_step = p_step
     WHERE id = p_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'RF-SA-01: ese superadministrador no existe' USING ERRCODE = 'KZP05';
    END IF;
    DELETE FROM public.platform_sessions WHERE admin_id = p_id;
    PERFORM public.platform_core_record(
        NULL, 'admin_second_factor_renewed', NULL, p_id, NULL, NULL);
END;
$$"""

_OPERATOR_REMOVE_SECOND_FACTOR = f"""
CREATE FUNCTION public.operator_remove_second_factor(p_email text)
RETURNS uuid LANGUAGE plpgsql {_HEAD} AS $$
DECLARE
    v_user uuid;
BEGIN
    SELECT u.id INTO v_user FROM public.users u WHERE u.email = p_email FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'RF-AC-04: no hay ninguna cuenta con ese email' USING ERRCODE = 'KZP05';
    END IF;
    UPDATE public.users
       SET second_factor_secret = NULL, second_factor_activated_at = NULL,
           second_factor_last_step = NULL, recovery_code_hashes = '{{}}'
     WHERE id = v_user AND second_factor_activated_at IS NOT NULL;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'RF-AC-04: esa cuenta no tiene segundo factor' USING ERRCODE = 'KZP07';
    END IF;
    DELETE FROM public.login_challenges WHERE user_id = v_user;
    PERFORM public.platform_core_record(NULL, 'second_factor_removed', NULL, v_user, NULL, NULL);
    -- El aviso a su dueño, en la misma transacción (como SqlAccountEmailQueue).
    PERFORM procrastinate.procrastinate_defer_jobs_v2(ARRAY[ROW(
        'correo'::varchar, 'kapataz.send_account_email'::varchar, 0, NULL::text, NULL::text,
        jsonb_build_object('kind', 'second_factor_removed', 'reference', v_user::text),
        NULL::timestamptz, NULL::procrastinate.procrastinate_lock_mode
    )::procrastinate.procrastinate_job_to_defer_v2]);
    RETURN v_user;
END;
$$"""

_OPERATOR_ONLY = {
    "operator_create_admin(uuid, text, text, bytea, bigint)": _CREATE_ADMIN,
    "operator_find_admin(text)": _FIND_ADMIN,
    "operator_renew_admin(uuid, text, bytea, bigint)": _RENEW_ADMIN,
    "operator_remove_second_factor(text)": _OPERATOR_REMOVE_SECOND_FACTOR,
}

# ------------------------------------------------------------------ consultas de la zona

# Solo un mes natural de España, como global_ai_usage (0017).
_CHECK_MONTH = """
    IF p_month IS NULL OR p_month <> (date_trunc('month', p_month AT TIME ZONE 'Europe/Madrid')
                                       AT TIME ZONE 'Europe/Madrid') THEN
        RAISE EXCEPTION 'ADR-028: el uso se pide desde el inicio de un mes natural'
            USING ERRCODE = 'KZU28';
    END IF;"""

_ACCOUNTS = f"""
CREATE FUNCTION public.platform_accounts(
    p_session text, p_month timestamptz, p_search text,
    p_before timestamptz, p_before_id uuid, p_limit integer)
RETURNS TABLE (tenant_id uuid, email text, kind text, created_at timestamptz,
               token_limit bigint, usage jsonb)
LANGUAGE plpgsql STABLE {_HEAD} AS $$
BEGIN
    PERFORM public.platform_session_admin(p_session);{_CHECK_MONTH}
    RETURN QUERY
    WITH page AS (
        SELECT t.id, u.email, t.kind, t.created_at, t.ai_token_limit
          FROM public.tenants t
          CROSS JOIN LATERAL (
              SELECT o.email::text AS email FROM public.users o
               WHERE o.tenant_id = t.id ORDER BY o.created_at, o.id LIMIT 1) u
         WHERE t.kind <> 'demo'
           AND (p_search IS NULL OR strpos(u.email, lower(p_search)) > 0)
           AND (p_before IS NULL OR (t.created_at, t.id) < (p_before, p_before_id))
         ORDER BY t.created_at DESC, t.id DESC
         LIMIT least(greatest(p_limit, 1), 101)
    )
    SELECT p.id, p.email, p.kind::text, p.created_at, p.ai_token_limit,
           coalesce((
               SELECT jsonb_agg(to_jsonb(m)) FROM (
                   SELECT a.model, sum(a.input_tokens)::bigint AS input_tokens,
                          sum(a.output_tokens)::bigint AS output_tokens,
                          sum(a.cache_creation_input_tokens)::bigint
                              AS cache_creation_input_tokens,
                          sum(a.cache_read_input_tokens)::bigint AS cache_read_input_tokens
                     FROM public.ai_usage a
                    -- La demostración cuenta con su cuenta padre.
                    WHERE a.tenant_id IN (
                              SELECT p.id UNION ALL
                              SELECT d.id FROM public.tenants d WHERE d.parent_tenant_id = p.id)
                      AND a.started_at >= p_month AND a.model IS NOT NULL
                    GROUP BY a.model) m), '[]'::jsonb)
      FROM page p ORDER BY p.created_at DESC, p.id DESC;
END;
$$"""

_MONTH_USAGE = f"""
CREATE FUNCTION public.platform_month_usage(p_session text, p_month timestamptz)
RETURNS TABLE (model text, input_tokens bigint, output_tokens bigint,
               cache_creation_input_tokens bigint, cache_read_input_tokens bigint)
LANGUAGE plpgsql STABLE {_HEAD} AS $$
BEGIN
    PERFORM public.platform_session_admin(p_session);{_CHECK_MONTH}
    RETURN QUERY
    SELECT a.model::text, sum(a.input_tokens)::bigint, sum(a.output_tokens)::bigint,
           sum(a.cache_creation_input_tokens)::bigint, sum(a.cache_read_input_tokens)::bigint
      FROM public.ai_usage a
     WHERE a.started_at >= p_month AND a.model IS NOT NULL
     GROUP BY a.model;
END;
$$"""

_ACCOUNT_COUNTS = f"""
CREATE FUNCTION public.platform_account_counts(p_session text)
RETURNS TABLE (kind text, accounts bigint)
LANGUAGE plpgsql STABLE {_HEAD} AS $$
BEGIN
    PERFORM public.platform_session_admin(p_session);
    RETURN QUERY SELECT t.kind::text, count(*) FROM public.tenants t
                  WHERE t.kind <> 'demo' GROUP BY t.kind;
END;
$$"""

_READ_CHANGES = f"""
CREATE FUNCTION public.platform_changes(
    p_session text, p_before timestamptz, p_before_id uuid, p_limit integer)
RETURNS TABLE (id uuid, occurred_at timestamptz, action text, actor text, admin_email text,
               setting text, subject_id uuid, old_value text, new_value text)
LANGUAGE plpgsql STABLE {_HEAD} AS $$
BEGIN
    PERFORM public.platform_session_admin(p_session);
    RETURN QUERY
    SELECT e.id, e.occurred_at, e.action::text, e.actor::text, a.email::text, e.setting::text,
           e.subject_id, e.old_value, e.new_value
      FROM public.platform_audit_events e
      LEFT JOIN public.platform_admins a ON a.id = e.admin_id
     WHERE p_before IS NULL OR (e.occurred_at, e.id) < (p_before, p_before_id)
     ORDER BY e.occurred_at DESC, e.id DESC
     LIMIT least(greatest(p_limit, 1), 101);
END;
$$"""

# La llama el worker, sin sesión: solo apunta lo que ha visto, nunca cambia el modelo.
_RECORD_NEWEST_OPUS = f"""
CREATE FUNCTION public.record_newest_opus(p_model text, p_released_at timestamptz)
RETURNS void LANGUAGE sql {_HEAD} AS $$
    UPDATE public.platform_settings
       SET newest_opus = p_model, newest_opus_released_at = p_released_at, models_checked_at = now()
     WHERE id = 1
$$"""

_APP_ONLY = {
    "platform_accounts(text, timestamptz, text, timestamptz, uuid, integer)": _ACCOUNTS,
    "platform_month_usage(text, timestamptz)": _MONTH_USAGE,
    "platform_account_counts(text)": _ACCOUNT_COUNTS,
    "platform_changes(text, timestamptz, uuid, integer)": _READ_CHANGES,
    "record_newest_opus(text, timestamptz)": _RECORD_NEWEST_OPUS,
}

_INTERNAL = {
    "platform_session_admin(text)": _SESSION_ADMIN,
    "platform_core_record(uuid, text, text, uuid, text, text)": _RECORD,
    "platform_core_change_setting(uuid, text, text)": _CHANGE_SETTING,
    "platform_core_activate_model(uuid, text, text, text, text, text)": _ACTIVATE_MODEL,
    "platform_core_revert_model(uuid)": _REVERT_MODEL,
    "platform_core_change_account_limit(uuid, uuid, bigint)": _CHANGE_ACCOUNT_LIMIT,
    "platform_core_create_courtesy_account(uuid, uuid, uuid, text, text)": _CREATE_COURTESY,
    "platform_core_allow_email(uuid, uuid, text)": _ALLOW_EMAIL,
    "platform_core_disallow_email(uuid, uuid)": _DISALLOW_EMAIL,
}

_SETTINGS_COLUMNS = (
    "allowed_models",
    "previous_claude_model",
    "newest_opus",
    "newest_opus_released_at",
    "models_checked_at",
    "ai_account_token_limit",
    "ai_global_token_limit",
    "grace_days",
    "read_only_days",
    "registration_open",
    "support_email",
)

_REMOVE_SECOND_FACTOR_OF_0035 = """
CREATE FUNCTION public.remove_second_factor(p_user_id uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    UPDATE public.users
       SET second_factor_secret = NULL, second_factor_activated_at = NULL,
           second_factor_last_step = NULL, recovery_code_hashes = '{}'
     WHERE id = p_user_id AND second_factor_activated_at IS NOT NULL;
    IF NOT FOUND THEN
        RETURN false;
    END IF;
    DELETE FROM public.login_challenges WHERE user_id = p_user_id;
    INSERT INTO public.platform_audit_events (action, subject_id)
    VALUES ('second_factor_removed', p_user_id);
    RETURN true;
END;
$$"""


def upgrade() -> None:
    _create_tables()
    _extend_settings()
    _extend_tenants()
    _extend_audit()
    op.drop_constraint(op.f(_SCOPE_CHECK), "auth_throttles", type_="check")
    op.create_check_constraint(op.f(_SCOPE_CHECK), "auth_throttles", f"scope IN {_SCOPES}")

    op.execute("DROP FUNCTION public.remove_second_factor(uuid)")
    for signature, body in _INTERNAL.items():
        _create_function(signature, body, None)
    for signature, body in _APP_ONLY.items():
        _create_function(signature, body, APP_ROLE)
    for signature, body in _OPERATOR_ONLY.items():
        _create_function(signature, body, OPERATOR_ROLE)
    for name, arguments, returns in _CHANGES:
        _create_function(*_entry("platform", name, arguments, returns), APP_ROLE)
        _create_function(*_entry("operator", name, arguments, returns), OPERATOR_ROLE)


def _create_function(signature: str, body: str, role: str | None) -> None:
    op.execute(body)
    op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
    if role is not None:
        op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO {role}")


def _create_tables() -> None:
    op.create_table(
        "platform_admins",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        # Cifrado y atado a su id (K5). Sin segundo factor comprobado no hay fila.
        sa.Column("second_factor_secret", sa.LargeBinary(), nullable=False),
        sa.Column("second_factor_last_step", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "email = lower(btrim(email))", name=op.f("ck_platform_admins_email_normalized")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_platform_admins")),
        sa.UniqueConstraint("email", name=op.f("uq_platform_admins_email")),
    )
    op.execute(f"GRANT SELECT ON public.platform_admins TO {APP_ROLE}")
    # Solo para gastar el código con el que se entra o se confirma.
    op.execute(f"GRANT UPDATE (second_factor_last_step) ON public.platform_admins TO {APP_ROLE}")

    op.create_table(
        "platform_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("admin_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        # Las tres las pone la base de datos: la app no puede abrir una sesión que dure más.
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "expires_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now() + interval '8 hours'"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "expires_at <= created_at + interval '8 hours'",
            name=op.f("ck_platform_sessions_lifetime"),
        ),
        sa.ForeignKeyConstraint(
            ["admin_id"],
            ["platform_admins.id"],
            name=op.f("fk_platform_sessions_admin_id_platform_admins"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_platform_sessions")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_platform_sessions_token_hash")),
    )
    op.create_index("ix_platform_sessions_admin_id", "platform_sessions", ["admin_id"])
    op.execute(f"GRANT SELECT, DELETE ON public.platform_sessions TO {APP_ROLE}")
    op.execute(f"GRANT INSERT (id, admin_id, token_hash) ON public.platform_sessions TO {APP_ROLE}")
    op.execute(f"GRANT UPDATE (last_seen_at) ON public.platform_sessions TO {APP_ROLE}")

    op.create_table(
        "platform_allowed_emails",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "email = lower(btrim(email))", name=op.f("ck_platform_allowed_emails_email_normalized")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_platform_allowed_emails")),
        sa.UniqueConstraint("email", name=op.f("uq_platform_allowed_emails_email")),
    )
    op.execute(f"GRANT SELECT ON public.platform_allowed_emails TO {APP_ROLE}")


def _extend_settings() -> None:
    table = "platform_settings"
    moment = sa.DateTime(timezone=True)
    # {modelo: {input, output, cache_creation, cache_read, allowed}}, con los
    # precios en dólares por millón de tokens y como texto: nunca float.
    op.add_column(
        table,
        sa.Column(
            "allowed_models", postgresql.JSONB(), server_default=sa.text("'{}'"), nullable=False
        ),
    )
    op.add_column(table, sa.Column("previous_claude_model", sa.Text(), nullable=True))
    op.add_column(table, sa.Column("newest_opus", sa.Text(), nullable=True))
    op.add_column(table, sa.Column("newest_opus_released_at", moment, nullable=True))
    op.add_column(table, sa.Column("models_checked_at", moment, nullable=True))
    for name, kind, default in (
        ("ai_account_token_limit", sa.BigInteger(), "2000000"),
        ("ai_global_token_limit", sa.BigInteger(), "25000000"),
        ("grace_days", sa.SmallInteger(), "14"),
        ("read_only_days", sa.SmallInteger(), "90"),
        ("registration_open", sa.Boolean(), "false"),
    ):
        op.add_column(table, sa.Column(name, kind, server_default=sa.text(default), nullable=False))
    op.add_column(table, sa.Column("support_email", sa.String(length=254), nullable=True))
    for name, condition in (
        ("allowed_models_object", "jsonb_typeof(allowed_models) = 'object'"),
        ("newest_opus_format", f"newest_opus ~ {_MODEL_FORMAT}"),
        ("token_limits", "ai_account_token_limit > 0 AND ai_global_token_limit > 0"),
        # Nunca menos de 7 (ADR-039); el máximo solo corta un error al teclear.
        ("deadlines", "grace_days BETWEEN 7 AND 365 AND read_only_days BETWEEN 7 AND 365"),
        ("support_email_format", "support_email ~ '^[^@[:space:]]+@[^@[:space:]]+$'"),
    ):
        op.create_check_constraint(op.f(f"ck_{table}_{name}"), table, condition)
    op.execute(
        "UPDATE public.platform_settings SET allowed_models = jsonb_build_object(claude_model, "
        "jsonb_build_object('input', '4', 'output', '20', 'cache_creation', '5', "
        "'cache_read', '0.20', 'allowed', true)) WHERE claude_model IS NOT NULL"
    )


def _extend_tenants() -> None:
    op.add_column("tenants", sa.Column("ai_token_limit", sa.BigInteger(), nullable=True))
    op.create_check_constraint(op.f("ck_tenants_ai_token_limit"), "tenants", "ai_token_limit > 0")
    # El listado de cuentas de la zona, por páginas, y el gasto del mes de todas a la vez
    # (también el de global_ai_usage, que hasta aquí leía la tabla entera).
    op.create_index(
        "ix_tenants_created_at_id",
        "tenants",
        ["created_at", "id"],
        postgresql_where=sa.text("kind <> 'demo'"),
    )
    op.create_index("ix_ai_usage_started_at", "ai_usage", ["started_at"])
    op.drop_constraint(op.f("ck_tenants_kind"), "tenants", type_="check")
    op.create_check_constraint(
        op.f("ck_tenants_kind"), "tenants", "kind IN ('standard', 'courtesy', 'demo')"
    )
    op.execute(_tenants_check_hierarchy("parent_kind = 'demo'"))
    # Ni una cuenta de cortesía ni un límite propio salen de la app sin dejar rastro.
    op.execute(
        "CREATE POLICY platform_only ON public.tenants AS RESTRICTIVE FOR INSERT "
        f"TO {APP_ROLE} WITH CHECK (kind <> 'courtesy' AND ai_token_limit IS NULL)"
    )


def _extend_audit() -> None:
    table = "platform_audit_events"
    # Lo que ya hay lo hizo el operador. Añadir la columna no dispara el trigger.
    op.add_column(
        table,
        sa.Column(
            "actor", sa.String(length=10), server_default=sa.text("'server'"), nullable=False
        ),
    )
    op.alter_column(table, "actor", server_default=None)
    op.add_column(table, sa.Column("admin_id", sa.Uuid(), nullable=True))
    op.add_column(table, sa.Column("setting", sa.String(length=40), nullable=True))
    op.add_column(table, sa.Column("old_value", sa.Text(), nullable=True))
    op.add_column(table, sa.Column("new_value", sa.Text(), nullable=True))
    op.alter_column(table, "subject_id", nullable=True)
    op.drop_constraint(op.f(_ACTION_CHECK), table, type_="check")
    op.create_check_constraint(op.f(_ACTION_CHECK), table, f"action IN {_ACTIONS}")
    op.create_check_constraint(
        op.f(f"ck_{table}_author"),
        table,
        "actor IN ('admin', 'server') AND (actor = 'admin') = (admin_id IS NOT NULL)",
    )
    op.create_check_constraint(
        op.f(f"ck_{table}_what"), table, "(setting IS NULL) <> (subject_id IS NULL)"
    )
    op.create_index("ix_platform_audit_events_occurred_at", table, ["occurred_at", "id"])


def downgrade() -> None:
    for name, arguments, returns in _CHANGES:
        for role_prefix in ("platform", "operator"):
            op.execute(f"DROP FUNCTION public.{_entry(role_prefix, name, arguments, returns)[0]}")
    for signature in (*_OPERATOR_ONLY, *_APP_ONLY, *_INTERNAL):
        op.execute(f"DROP FUNCTION public.{signature}")

    op.execute("DELETE FROM public.auth_throttles WHERE scope LIKE 'platform%'")
    op.drop_constraint(op.f(_SCOPE_CHECK), "auth_throttles", type_="check")
    op.create_check_constraint(op.f(_SCOPE_CHECK), "auth_throttles", f"scope IN {_OLD_SCOPES}")

    _restore_audit()
    _restore_tenants()

    for name in (
        "allowed_models_object",
        "newest_opus_format",
        "token_limits",
        "deadlines",
        "support_email_format",
    ):
        op.drop_constraint(op.f(f"ck_platform_settings_{name}"), "platform_settings", type_="check")
    for column in reversed(_SETTINGS_COLUMNS):
        op.drop_column("platform_settings", column)
    op.drop_table("platform_allowed_emails")
    op.drop_table("platform_sessions")
    op.drop_table("platform_admins")

    op.execute(_REMOVE_SECOND_FACTOR_OF_0035)
    op.execute("REVOKE ALL ON FUNCTION public.remove_second_factor(uuid) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION public.remove_second_factor(uuid) TO {APP_ROLE}")


def _restore_audit() -> None:
    table = "platform_audit_events"
    op.drop_index("ix_platform_audit_events_occurred_at", table_name=table)
    op.execute(f"ALTER TABLE public.{table} DISABLE TRIGGER platform_audit_events_append_only")
    op.execute(f"DELETE FROM public.{table} WHERE action <> 'second_factor_removed'")
    op.execute(f"ALTER TABLE public.{table} ENABLE TRIGGER platform_audit_events_append_only")
    for name in ("what", "author"):
        op.drop_constraint(op.f(f"ck_{table}_{name}"), table, type_="check")
    op.drop_constraint(op.f(_ACTION_CHECK), table, type_="check")
    op.create_check_constraint(op.f(_ACTION_CHECK), table, "action IN ('second_factor_removed')")
    op.alter_column(table, "subject_id", nullable=False)
    for column in ("new_value", "old_value", "setting", "admin_id", "actor"):
        op.drop_column(table, column)


def _restore_tenants() -> None:
    op.drop_index("ix_ai_usage_started_at", table_name="ai_usage")
    op.drop_index("ix_tenants_created_at_id", table_name="tenants")
    op.execute("DROP POLICY platform_only ON public.tenants")
    op.execute("ALTER TABLE public.tenants DISABLE TRIGGER tenants_check_hierarchy")
    op.execute("UPDATE public.tenants SET kind = 'standard' WHERE kind = 'courtesy'")
    op.execute("ALTER TABLE public.tenants ENABLE TRIGGER tenants_check_hierarchy")
    op.execute(_tenants_check_hierarchy("parent_kind IS DISTINCT FROM 'standard'"))
    op.drop_constraint(op.f("ck_tenants_kind"), "tenants", type_="check")
    op.create_check_constraint(op.f("ck_tenants_kind"), "tenants", "kind IN ('standard', 'demo')")
    op.drop_constraint(op.f("ck_tenants_ai_token_limit"), "tenants", type_="check")
    op.drop_column("tenants", "ai_token_limit")
