"""Subir un límite de IA desde la zona pide el código (Bloque 10, fase 5).

Revision ID: 0037_codigo_al_subir_un_limite
Revises: 0036_superadministracion
Create Date: 2026-12-29

S10-42, K22 (Borja, 29/12/2026). ``platform_change_setting`` y ``platform_change_account_limit``
reciben si el cambio se ha confirmado con el código. Sin confirmar, no suben un límite:
``KZP08``. Lo deciden ellas, con la fila bloqueada, y no la app: si alguien baja el límite a la
vez, un cambio que al empezar no lo subía no puede deshacer la bajada.

Las de ``operator_…`` no cambian: en el servidor, el acceso ya es la confirmación.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0037_codigo_al_subir_un_limite"
down_revision: str | Sequence[str] | None = "0036_superadministracion"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "kapataz_app"
_HEAD = "SECURITY DEFINER SET search_path = pg_catalog, pg_temp"

_CHANGE_SETTING = f"""
CREATE FUNCTION public.platform_change_setting(
    p_session text, p_setting text, p_value text, p_confirmed boolean)
RETURNS boolean LANGUAGE plpgsql {_HEAD} AS $$
DECLARE
    v_admin uuid := public.platform_session_admin(p_session);
    v_current bigint;
BEGIN
    IF p_confirmed IS NOT TRUE
       AND p_setting IN ('ai_account_token_limit', 'ai_global_token_limit') THEN
        IF p_value IS NULL OR p_value !~ '^[0-9]{{1,16}}$' THEN
            RAISE EXCEPTION 'RF-SA-03: ese límite no es válido' USING ERRCODE = 'KZP04';
        END IF;
        SELECT CASE p_setting WHEN 'ai_account_token_limit' THEN s.ai_account_token_limit
                              ELSE s.ai_global_token_limit END
          INTO STRICT v_current FROM public.platform_settings s WHERE s.id = 1 FOR UPDATE;
        IF p_value::bigint > v_current THEN
            RAISE EXCEPTION 'K22: subir un límite pide el código' USING ERRCODE = 'KZP08';
        END IF;
    END IF;
    RETURN public.platform_core_change_setting(v_admin, p_setting, p_value);
END;
$$"""

_CHANGE_ACCOUNT_LIMIT = f"""
CREATE FUNCTION public.platform_change_account_limit(
    p_session text, p_tenant uuid, p_limit bigint, p_confirmed boolean)
RETURNS boolean LANGUAGE plpgsql {_HEAD} AS $$
DECLARE
    v_admin uuid := public.platform_session_admin(p_session);
    v_default bigint;
    v_own bigint;
BEGIN
    IF p_confirmed IS NOT TRUE THEN
        -- Sin límite propio vale el de la plataforma: quitarlo también puede ser subirlo.
        SELECT s.ai_account_token_limit INTO STRICT v_default
          FROM public.platform_settings s WHERE s.id = 1 FOR SHARE;
        SELECT t.ai_token_limit INTO v_own FROM public.tenants t
         WHERE t.id = p_tenant AND t.kind <> 'demo' FOR NO KEY UPDATE;
        IF FOUND AND coalesce(p_limit, v_default) > coalesce(v_own, v_default) THEN
            RAISE EXCEPTION 'K22: subir un límite pide el código' USING ERRCODE = 'KZP08';
        END IF;
    END IF;
    RETURN public.platform_core_change_account_limit(v_admin, p_tenant, p_limit);
END;
$$"""

_NEW = {
    "platform_change_setting(text, text, text, boolean)": _CHANGE_SETTING,
    "platform_change_account_limit(text, uuid, bigint, boolean)": _CHANGE_ACCOUNT_LIMIT,
}

# Las de la 0036.
_OLD = {
    "platform_change_setting(text, text, text)": f"""
CREATE FUNCTION public.platform_change_setting(p_session text, p_setting text, p_value text)
RETURNS boolean LANGUAGE sql {_HEAD} AS $$
    SELECT public.platform_core_change_setting(
        public.platform_session_admin(p_session), p_setting, p_value)
$$""",
    "platform_change_account_limit(text, uuid, bigint)": f"""
CREATE FUNCTION public.platform_change_account_limit(
    p_session text, p_tenant uuid, p_limit bigint)
RETURNS boolean LANGUAGE sql {_HEAD} AS $$
    SELECT public.platform_core_change_account_limit(
        public.platform_session_admin(p_session), p_tenant, p_limit)
$$""",
}


def _replace(old: dict[str, str], new: dict[str, str]) -> None:
    for signature in old:
        op.execute(f"DROP FUNCTION public.{signature}")
    for signature, body in new.items():
        op.execute(body)
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO {APP_ROLE}")


def upgrade() -> None:
    _replace(_OLD, _NEW)


def downgrade() -> None:
    _replace(_NEW, _OLD)
