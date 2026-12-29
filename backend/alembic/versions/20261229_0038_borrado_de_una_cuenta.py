"""Borrado de los datos de una cuenta y de los documentos descartados (Bloque 10, fase 8).

Revision ID: 0038_borrado_de_una_cuenta
Revises: 0037_codigo_al_subir_un_limite
Create Date: 2026-12-29

ADR-039. ``delete_account_data(tenant_id)`` es la única que borra datos protegidos. De momento
solo admite el espacio de demostración de la cuenta fijada en la transacción (RF-CF-04): el
cierre de cuenta y el fin de la solo lectura llegan con sus fechas (RF-AC-06, RN-12). Cualquier
otra cuenta, exista o no, da el mismo error, ``KZD01``.

Los triggers de protección siguen activos. La función apunta en ``account_deletions`` la cuenta y
la transacción, y cada trigger deja pasar un ``DELETE`` solo si coinciden las dos. La fila se
borra al terminar: el permiso no sale de la función. La app la puede leer, porque los triggers
corren con su rol, pero no escribir. ``UPDATE`` y ``TRUNCATE`` siguen prohibidos siempre.

Lo que no se borra: el uso de IA y el audio dictado pasan a la cuenta, que es quien los paga y con
quien comparten el límite (ADR-028, S9-03). Si se borraran, vaciar la demostración devolvería el
límite. Una petición de IA en curso cuenta por lo que reservó, porque ya nadie podrá cerrarla.

``account_file_purges`` guarda las carpetas que faltan por borrar del disco. Con alguna pendiente,
la migración no se deshace.

La app gana ``DELETE`` sobre ``source_documents``, y una política restrictiva solo le deja borrar
los descartados y los fallidos, que nunca han tenido histórico ni compra (S4-11).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0038_borrado_de_una_cuenta"
down_revision: str | Sequence[str] | None = "0037_codigo_al_subir_un_limite"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "kapataz_app"

_PERMIT = """IF EXISTS (SELECT 1 FROM public.account_deletions d
                   WHERE d.tenant_id = OLD.tenant_id AND d.xact_id = pg_current_xact_id()) THEN
            RETURN OLD;
        END IF;"""


def _invoices(permit: str) -> str:
    return f"""
CREATE OR REPLACE FUNCTION public.invoices_immutable_when_issued()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        {permit}
        IF OLD.status = 'issued' THEN
            RAISE EXCEPTION 'RN-F-02: una factura emitida no se borra; se rectifica.'
                USING ERRCODE = 'KZF02';
        END IF;
        RETURN OLD;
    END IF;
    IF OLD.status = 'issued' AND to_jsonb(NEW) IS DISTINCT FROM to_jsonb(OLD) THEN
        RAISE EXCEPTION 'RN-F-02: una factura emitida no se modifica; se rectifica.'
            USING ERRCODE = 'KZF02';
    END IF;
    RETURN NEW;
END;
$$"""


def _invoice_children(permit: str) -> str:
    return f"""
CREATE OR REPLACE FUNCTION public.invoice_children_immutable_when_issued()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    invoice_ids uuid[] := ARRAY[]::uuid[];
    parent_status text;
BEGIN
    IF TG_OP = 'DELETE' THEN
        {permit}
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        invoice_ids := invoice_ids || (to_jsonb(NEW) ->> TG_ARGV[0])::uuid;
    END IF;
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        invoice_ids := invoice_ids || (to_jsonb(OLD) ->> TG_ARGV[0])::uuid;
    END IF;
    FOR parent_status IN
        SELECT i.status FROM public.invoices i WHERE i.id = ANY (invoice_ids)
        ORDER BY i.id FOR SHARE
    LOOP
        IF parent_status = 'issued' THEN
            RAISE EXCEPTION 'RN-F-02: % de una factura emitida no se modifica.', TG_TABLE_NAME
                USING ERRCODE = 'KZF02';
        END IF;
    END LOOP;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$"""


def _billing_records(permit: str) -> str:
    # Los campos que sí cambian: el resultado del envío (migración 0003).
    submission = (
        "ARRAY['submission_status', 'error_code', 'error_description', 'submission_csv', "
        "'submitted_at', 'sent_with_incident']"
    )
    return f"""
CREATE OR REPLACE FUNCTION public.billing_records_append_only()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        {permit}
        RAISE EXCEPTION 'RN-F-07: un registro de facturación no se borra.'
            USING ERRCODE = 'KZF07';
    END IF;
    IF to_jsonb(NEW) - {submission} IS DISTINCT FROM to_jsonb(OLD) - {submission} THEN
        RAISE EXCEPTION 'RN-F-07: de un registro solo cambia el resultado del envío.'
            USING ERRCODE = 'KZF07';
    END IF;
    RETURN NEW;
END;
$$"""


def _quote_versions(permit: str) -> str:
    return f"""
CREATE OR REPLACE FUNCTION public.quote_versions_check_change()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        {permit}
    END IF;
    IF OLD.sent_at IS NOT NULL
       AND (TG_OP = 'DELETE' OR to_jsonb(NEW) IS DISTINCT FROM to_jsonb(OLD)) THEN
        RAISE EXCEPTION 'ADR-034: una versión enviada de un presupuesto no cambia'
            USING ERRCODE = 'KZQ02';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END
$$"""


def _quote_lines(permit: str) -> str:
    return f"""
CREATE OR REPLACE FUNCTION public.quote_lines_check_sent()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    version_ids uuid[] := ARRAY[]::uuid[];
BEGIN
    IF TG_OP = 'DELETE' THEN
        {permit}
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        version_ids := version_ids || NEW.quote_version_id;
    END IF;
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        version_ids := version_ids || OLD.quote_version_id;
    END IF;
    IF EXISTS (
        SELECT 1 FROM public.quote_versions v
        WHERE v.id = ANY (version_ids) AND v.sent_at IS NOT NULL
    ) THEN
        RAISE EXCEPTION 'ADR-034: las líneas de una versión enviada no cambian'
            USING ERRCODE = 'KZQ02';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END
$$"""


def _audit_events(permit: str) -> str:
    return f"""
CREATE OR REPLACE FUNCTION public.audit_events_append_only()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        {permit}
    END IF;
    RAISE EXCEPTION 'ADR-035: el registro de eventos solo admite inserciones'
        USING ERRCODE = 'KZA01';
END
$$"""


# Hasta la 0037, el registro de eventos dejaba borrar cualquier fila de una demostración.
_DEMO_EVENTS = """IF EXISTS (
            SELECT 1 FROM public.tenants t WHERE t.id = OLD.tenant_id AND t.kind = 'demo'
        ) THEN
            RETURN OLD;
        END IF;"""

_GUARDS = (_invoices, _invoice_children, _billing_records, _quote_versions, _quote_lines)

# Los hijos, antes que sus padres. Lo que no está aquí cae en cascada: las líneas de un
# presupuesto o de una factura, los mensajes y las propuestas de una conversación, los pasos de
# un turno, los vectores, y las extracciones, el histórico y las compras de un documento.
_DELETE_ORDER = (
    "audit_events",
    "payment_voids",
    "payments",
    "billing_chain_heads",
    "billing_records",
    "invoice_corrections",
    "invoice_lines",
    "invoices",
    "series_counters",
    "conversations",
    "agent_runs",
    "chunks",
    "quotes",
    "source_documents",
    "suppliers",
    "customers",
    "catalog_suggestion_dismissals",
    "catalog_items",
    "professional",
)

_DELETES = "\n".join(
    f"    DELETE FROM public.{table} WHERE tenant_id = p_tenant;" for table in _DELETE_ORDER
)

_DELETE_ACCOUNT_DATA = f"""
CREATE FUNCTION public.delete_account_data(p_tenant uuid)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    v_account uuid := nullif(current_setting('app.tenant_id', true), '')::uuid;
BEGIN
    -- El tope de dictado, lo primero, como StartTranscription: quien esté sumando el audio del día
    -- de la cuenta y de su espacio no lo ve a medio traspasar.
    PERFORM pg_advisory_xact_lock(hashtextextended('kapataz.voice_quota:' || v_account, 0));
    -- La cuenta, antes que su espacio, como al reservar uso de IA (ADR-028): así nadie suma el
    -- consumo a medio traspasar.
    PERFORM 1 FROM public.tenants t WHERE t.id = v_account FOR NO KEY UPDATE;
    -- Desde aquí nadie escribe en el espacio: toda fila nueva espera a la de su cuenta.
    PERFORM 1 FROM public.tenants t
      WHERE t.id = p_tenant AND t.kind = 'demo' AND t.parent_tenant_id = v_account FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'ADR-039: esa cuenta no se puede borrar' USING ERRCODE = 'KZD01';
    END IF;

    INSERT INTO public.account_deletions (tenant_id, xact_id)
    VALUES (p_tenant, pg_current_xact_id())
    ON CONFLICT (tenant_id) DO UPDATE SET xact_id = excluded.xact_id;

    UPDATE public.sessions s SET in_demo = false
      FROM public.users u
     WHERE u.tenant_id = v_account AND s.user_id = u.id AND s.in_demo;

    -- Una petición en curso cuenta por lo que reservó, que ya son tokens de entrada; una
    -- abandonada (más de diez minutos, como PENDING_TTL), por nada.
    UPDATE public.ai_usage a
       SET tenant_id = v_account, source_document_id = NULL, agent_run_id = NULL,
           input_tokens = CASE
               WHEN a.status = 'pending' AND a.started_at >= now() - interval '10 minutes'
               THEN a.reserved_tokens ELSE a.input_tokens END,
           status = CASE WHEN a.status = 'pending' THEN 'failed' ELSE a.status END,
           finished_at = coalesce(a.finished_at, now())
     WHERE a.tenant_id = p_tenant;
    -- Del dictado queda la duración, para el tope diario; el texto, no.
    UPDATE public.transcriptions t
       SET tenant_id = v_account, text = NULL,
           status = CASE WHEN t.status IN ('queued', 'running') THEN 'cancelled'
                         ELSE t.status END,
           finished_at = coalesce(t.finished_at, greatest(now(), t.created_at))
     WHERE t.tenant_id = p_tenant;

    -- Una tarea en curso no encontrará nada que hacer. Las de transcribir se quedan: son las que
    -- borran el audio, y no transcriben un dictado cancelado (S9-02).
    DELETE FROM procrastinate.procrastinate_jobs j
     WHERE j.args ->> 'tenant_id' = p_tenant::text AND j.status <> 'doing'
       AND j.task_name <> 'kapataz.transcribe';
{_DELETES}
    DELETE FROM public.tenants WHERE id = p_tenant;

    INSERT INTO public.account_file_purges (tenant_id) VALUES (p_tenant)
    ON CONFLICT (tenant_id) DO NOTHING;
    DELETE FROM public.account_deletions WHERE tenant_id = p_tenant;
END;
$$"""


def upgrade() -> None:
    op.execute(
        "CREATE TABLE public.account_deletions ("
        "tenant_id uuid NOT NULL, xact_id xid8 NOT NULL, "
        "CONSTRAINT pk_account_deletions PRIMARY KEY (tenant_id))"
    )
    op.execute(f"GRANT SELECT ON public.account_deletions TO {APP_ROLE}")
    op.execute(
        "CREATE TABLE public.account_file_purges ("
        "tenant_id uuid NOT NULL, requested_at timestamptz NOT NULL DEFAULT now(), "
        "CONSTRAINT pk_account_file_purges PRIMARY KEY (tenant_id))"
    )
    op.execute(f"GRANT SELECT, DELETE ON public.account_file_purges TO {APP_ROLE}")

    for guard in _GUARDS:
        op.execute(guard(_PERMIT))
    op.execute(_audit_events(_PERMIT))

    op.execute(_DELETE_ACCOUNT_DATA)
    op.execute("REVOKE ALL ON FUNCTION public.delete_account_data(uuid) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION public.delete_account_data(uuid) TO {APP_ROLE}")

    op.execute(
        "CREATE POLICY only_never_approved ON public.source_documents AS RESTRICTIVE "
        f"FOR DELETE TO {APP_ROLE} USING (status IN ('discarded', 'failed'))"
    )
    op.execute(f"GRANT DELETE ON public.source_documents TO {APP_ROLE}")


def downgrade() -> None:
    # Sin la tabla, nada recordaría que esos ficheros siguen en el disco.
    op.execute(
        """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.account_file_purges) THEN
        RAISE EXCEPTION 'ADR-039: hay carpetas de cuentas borradas sin borrar del disco; '
            'espera a kapataz.purge_account_files antes de deshacer la 0038.';
    END IF;
END
$$"""
    )
    op.execute(f"REVOKE DELETE ON public.source_documents FROM {APP_ROLE}")
    op.execute("DROP POLICY only_never_approved ON public.source_documents")
    op.execute("DROP FUNCTION public.delete_account_data(uuid)")
    for guard in _GUARDS:
        op.execute(guard(""))
    op.execute(_audit_events(_DEMO_EVENTS))
    op.execute("DROP TABLE public.account_file_purges")
    op.execute("DROP TABLE public.account_deletions")
