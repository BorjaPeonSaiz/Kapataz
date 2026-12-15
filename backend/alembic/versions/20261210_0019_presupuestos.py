"""Presupuestos y registro de eventos de negocio (Bloque 7, fase 2.0b; ADR-034 y ADR-035).

Revision ID: 0019_presupuestos
Revises: 0018_uso_por_turno_y_consultas
Create Date: 2026-12-10

El dominio ya tiene estas reglas (``domain/billing/quote.py``,
``domain/audit``); la migración las repite donde la base de datos puede, como
última barrera (arquitectura §5.2 y §5.4).

- **``quotes``**:
  - ``lock_version`` (bloqueo optimista, ADR-034): ``SqlQuoteRepository.save``
    actualiza con ``WHERE lock_version = :leído`` y lo incrementa.
  - El trigger ``quotes_check_update`` (``KZQ01``) impide cambiar el número
    (``series``, ``year``, ``number``) y el cliente, también al propietario.
  - El número sale de ``MAX(number) + 1`` con ``pg_advisory_xact_lock``
    (``next_number``), sin contador: ``uq_quotes_number`` es su índice.
  - Índice parcial ``ix_quotes_tenant_id_sent`` para la tarea diaria que
    caduca los enviados.
  - Sin ``DELETE`` para ``kapataz_app`` (P3), como hasta ahora.
- **``quote_versions``**:
  - ``recipient_type`` admite nulo: un borrador puede no tenerlo (D2).
  - Columnas nuevas: ``subject``, ``conditions``, ``validity_days`` y
    ``sent_at``, con sus ``CHECK``. Una versión enviada tiene su fecha de
    validez (la del envío en España más los días), el destinatario y, con un
    particular o una comunidad, la vivienda.
  - El trigger ``quote_versions_check_change`` (``KZQ02``) rechaza cambiar o
    borrar una versión enviada. Una versión sin enviar se cambia (también al
    enviarla) y se borra (``discard_new_version``).
- **``quote_lines``**:
  - ``unit`` y la mediana completa del origen (``_min``, ``_max``,
    ``_excluded``), y la clase de la cita (``price_source_reference_kind``).
  - La propuesta que el usuario sustituyó a mano (``proposed_*``, columnas
    tipadas, sin ``jsonb``): con ella la pantalla enseña «Cambiado por ti.
    Antes: …» (``docs/07`` §2).
  - El trigger ``quote_lines_check_sent`` (``KZQ02``) rechaza insertar,
    cambiar o borrar líneas de una versión enviada. Por eso el repositorio
    inserta una versión enviada sin ``sent_at``, después sus líneas y por
    último la marca enviada.
- **``catalog_items.archived_at``**: archivar no borra (``docs/07`` §9.3).
- **``catalog_suggestion_dismissals``**: las sugerencias del histórico que el
  usuario descartó (``docs/07`` §9.4), con el concepto y la unidad en la forma
  en que se comparan. RLS como el resto; la app las inserta y las lee.
- **``audit_events``** (ADR-035): solo inserción. RLS como el resto, índice
  ``(tenant_id, subject_id, occurred_at)`` y el trigger ``KZA01`` que
  rechaza ``UPDATE``, ``DELETE`` y ``TRUNCATE``, también al propietario. La
  excepción es el borrado de las filas de un espacio de demostración
  (``tenants.kind = 'demo'``), que hará la función de mantenimiento: la app
  no tiene ``DELETE`` y el trigger solo deja borrar filas de ese tipo de
  cuenta. ``user_id`` apunta a ``users`` sin la cuenta: en el espacio de
  demostración actúa el usuario de la cuenta padre.
- **``pending_actions``** (ADR-035, D5): ``result_kind`` y ``result_id``,
  las dos nulas o las dos con valor, solo en una ejecutada y del tipo de su
  herramienta. ``KZR04`` las deja escribir solo al pasar de confirmada a
  ejecutada, y ``kapataz_app`` gana ``UPDATE`` de esas dos columnas.

**Relleno de lo que cargó ``seed_demo``** (ADR-034): ``sent_at`` toma la
hora de alta de la versión en las enviadas (las anteriores a la actual y la
actual de un presupuesto que no está en borrador); ``validity_days`` es
``valid_until`` menos el día de alta en España si cae entre 1 y 365, y si no,
30; en las enviadas, ``valid_until`` se vuelve a calcular desde el envío y, en
los borradores, queda nulo. Las citas del catálogo ganan su clase. Si hay una
línea con mediana, la migración falla en vez de inventar su rango (como la
0004 con ``KZF14``); las muestras de una línea que no es de mediana se quitan,
porque el dominio ya no las admite.

Funciones nuevas con ``search_path = pg_catalog, pg_temp`` y tablas con su
esquema (0013).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0019_presupuestos"
down_revision: str | Sequence[str] | None = "0018_uso_por_turno_y_consultas"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "kapataz_app"
_CURRENT_TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"
_SPAIN = "Europe/Madrid"

# QuoteVersion del dominio: MAX_VALIDITY_DAYS, DEFAULT_VALIDITY_DAYS y
# MAX_CONDITIONS_LENGTH; MAX_SUBJECT_LENGTH del histórico; MAX_UNIT_LENGTH del catálogo.
MAX_VALIDITY_DAYS = 365
DEFAULT_VALIDITY_DAYS = 30
MAX_SUBJECT_LENGTH = 200
MAX_CONDITIONS_LENGTH = 2000
MAX_UNIT_LENGTH = 20
# RN-07: la mediana se propone con 3 muestras o más (MIN_SAMPLES).
MIN_SAMPLES = 3

_PROPOSED_KINDS = "('catalog', 'history_median', 'similar_quote')"
_REFERENCE_KINDS = "('catalog_item', 'quote', 'historical_quote')"
_ACTORS = "('user', 'agent_confirmed', 'system')"
_EVENT_TYPES = (
    "('quote_created', 'quote_version_created', 'quote_sent', 'quote_accepted', "
    "'quote_rejected', 'quote_expired')"
)
_RESULT_KINDS = "('quote', 'invoice', 'payment')"

# Como el asunto del histórico (migración 0014, ``is_subject_text``).
_SUBJECT_CHECK = (
    f"subject IS NULL OR (char_length(subject) BETWEEN 1 AND {MAX_SUBJECT_LENGTH} "
    "AND subject = btrim(subject) AND strpos(subject, '  ') = 0 "
    "AND subject !~ '[[:cntrl:]]')"
)
# Varias líneas: el salto de línea es el único carácter de control (``is_conditions_text``).
_CONDITIONS_CHECK = (
    f"conditions IS NULL OR (char_length(conditions) BETWEEN 1 AND {MAX_CONDITIONS_LENGTH} "
    "AND conditions = btrim(conditions, E' \\n') "
    "AND translate(conditions, E'\\n', '') !~ '[[:cntrl:]]')"
)


def _source_checks(prefix: str) -> dict[str, str]:
    """``CHECK`` de un origen de precio: el de la línea (``""``) o el sustituido (``proposed_``).

    Las mismas reglas que ``PriceSource``: la mediana lleva sus muestras, su
    rango y las excluidas, y el precio dentro del rango; el catálogo y un
    presupuesto parecido citan un documento de su clase.
    """
    source = f"{prefix}price_source"
    price = f"{prefix}unit_price"
    is_median = f"COALESCE({source} = 'history_median', false)"
    cites = f"COALESCE({source} IN ('catalog', 'similar_quote'), false)"
    return {
        f"{prefix}median_fields": (
            f"{is_median} = ({source}_samples IS NOT NULL) "
            f"AND {is_median} = ({source}_min IS NOT NULL) "
            f"AND {is_median} = ({source}_max IS NOT NULL) "
            f"AND {is_median} = ({source}_excluded IS NOT NULL)"
        ),
        f"{prefix}median_values": (
            f"({source}_samples IS NULL OR {source}_samples >= {MIN_SAMPLES}) "
            f"AND ({source}_excluded IS NULL OR {source}_excluded >= 0) "
            f"AND ({source}_min IS NULL OR (0 < {source}_min AND {source}_min <= {source}_max "
            f"AND {price} BETWEEN {source}_min AND {source}_max))"
        ),
        f"{prefix}reference": (
            f"{cites} = ({source}_reference_id IS NOT NULL) "
            f"AND {cites} = ({source}_reference_kind IS NOT NULL) "
            f"AND ({source}_reference_kind IS NULL "
            f"OR ({source} = 'catalog' AND {source}_reference_kind = 'catalog_item') "
            f"OR ({source} = 'similar_quote' "
            f"AND {source}_reference_kind IN ('quote', 'historical_quote')))"
        ),
    }


_LINE_CHECKS = {
    **_source_checks(""),
    **_source_checks("proposed_"),
    "unit": (
        f"unit IS NULL OR (char_length(unit) BETWEEN 1 AND {MAX_UNIT_LENGTH} "
        "AND unit = btrim(unit) AND unit !~ '[[:cntrl:]]')"
    ),
    "price_source_reference_kind_values": (
        f"price_source_reference_kind IS NULL OR price_source_reference_kind IN {_REFERENCE_KINDS}"
    ),
    "proposed": (
        "(proposed_unit_price IS NULL) = (proposed_price_source IS NULL) "
        "AND (proposed_price_source IS NULL OR (price_source = 'manual' "
        f"AND proposed_price_source IN {_PROPOSED_KINDS} AND proposed_unit_price >= 0))"
    ),
}

_VERSION_CHECKS = {
    "validity_days": f"validity_days BETWEEN 1 AND {MAX_VALIDITY_DAYS}",
    "sent_valid_until": "(sent_at IS NULL) = (valid_until IS NULL)",
    "sent_after_created": "sent_at IS NULL OR sent_at >= created_at",
    # RN-F-13: una versión enviada dice para quién es la obra y, si hace falta, la vivienda.
    "sent_complete": (
        "sent_at IS NULL OR (recipient_type IS NOT NULL "
        "AND (recipient_type = 'business' OR dwelling_over_two_years IS NOT NULL))"
    ),
    # D1 de docs/07: la validez cuenta desde el día del envío en España.
    "valid_until_from_sent": (
        f"sent_at IS NULL OR valid_until = (sent_at AT TIME ZONE '{_SPAIN}')::date + validity_days"
    ),
    "subject": _SUBJECT_CHECK,
    "conditions": _CONDITIONS_CHECK,
}

_PENDING_ACTION_CHECKS = {
    "result_kind": f"result_kind IS NULL OR result_kind IN {_RESULT_KINDS}",
    "result": (
        "(result_kind IS NULL) = (result_id IS NULL) "
        "AND (result_kind IS NULL OR status = 'executed')"
    ),
    # RESULT_KIND_BY_TOOL del dominio: cada herramienta crea lo suyo.
    "result_of_tool": (
        "result_kind IS NULL OR result_kind = CASE tool "
        "WHEN 'proponer_presupuesto' THEN 'quote' "
        "WHEN 'proponer_cobro' THEN 'payment' "
        "ELSE 'invoice' END"
    ),
}

_HEADER = "RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS"

# ADR-034: el número y el cliente no cambian nunca.
_QUOTES_CHECK_UPDATE = f"""
CREATE FUNCTION public.quotes_check_update() {_HEADER} $$
BEGIN
    IF (NEW.id, NEW.tenant_id, NEW.series, NEW.year, NEW.number, NEW.customer_id)
       IS DISTINCT FROM
       (OLD.id, OLD.tenant_id, OLD.series, OLD.year, OLD.number, OLD.customer_id) THEN
        RAISE EXCEPTION 'ADR-034: el número y el cliente de un presupuesto no cambian'
            USING ERRCODE = 'KZQ01';
    END IF;
    RETURN NEW;
END
$$
"""

# ADR-034: una versión enviada no cambia ni se borra. La de un borrador sí, y
# también se envía (sent_at pasa de nulo a un valor).
_VERSIONS_CHECK_CHANGE = f"""
CREATE FUNCTION public.quote_versions_check_change() {_HEADER} $$
BEGIN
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
$$
"""

# ADR-034: las líneas de una versión enviada tampoco. Al borrar en cascada una
# versión sin enviar, la versión ya no se ve y sus líneas se borran.
_LINES_CHECK_SENT = f"""
CREATE FUNCTION public.quote_lines_check_sent() {_HEADER} $$
DECLARE
    version_ids uuid[] := ARRAY[]::uuid[];
BEGIN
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
$$
"""

# ADR-035: solo inserción. Borrar solo vale para las filas de un espacio de
# demostración (la función de mantenimiento, §5.4): la app no tiene DELETE.
_AUDIT_EVENTS_APPEND_ONLY = f"""
CREATE FUNCTION public.audit_events_append_only() {_HEADER} $$
BEGIN
    IF TG_OP = 'DELETE' AND EXISTS (
        SELECT 1 FROM public.tenants t WHERE t.id = OLD.tenant_id AND t.kind = 'demo'
    ) THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'ADR-035: el registro de eventos solo admite inserciones'
        USING ERRCODE = 'KZA01';
END
$$
"""

# KZR04 de la 0017 más el resultado (ADR-035): solo se escribe al ejecutar.
_PENDING_ACTIONS_CHECK_UPDATE_BODY = """
BEGIN
    IF (NEW.id, NEW.tenant_id, NEW.user_id, NEW.conversation_id, NEW.tool, NEW.payload,
        NEW.content_hash, NEW.signature, NEW.created_at, NEW.expires_at)
       IS DISTINCT FROM
       (OLD.id, OLD.tenant_id, OLD.user_id, OLD.conversation_id, OLD.tool, OLD.payload,
        OLD.content_hash, OLD.signature, OLD.created_at, OLD.expires_at) THEN
        RAISE EXCEPTION 'RN-04: el contenido de una acción pendiente no cambia'
            USING ERRCODE = 'KZR04';
    END IF;
    -- La traza solo se suelta (ON DELETE SET NULL); nunca se cambia por otra.
    IF NEW.agent_run_id IS DISTINCT FROM OLD.agent_run_id AND NEW.agent_run_id IS NOT NULL THEN
        RAISE EXCEPTION 'RN-04: una acción pendiente no cambia de turno'
            USING ERRCODE = 'KZR04';
    END IF;
    %(result_check)s
    IF NEW.status = OLD.status THEN
        IF (NEW.resolved_at, NEW.executed_at) IS DISTINCT FROM (OLD.resolved_at, OLD.executed_at)
        THEN
            RAISE EXCEPTION 'RN-04: las horas de una acción pendiente solo cambian con su estado'
                USING ERRCODE = 'KZR04';
        END IF;
    ELSIF NOT ((OLD.status = 'pending' AND NEW.status IN ('confirmed', 'discarded', 'expired'))
               OR (OLD.status = 'confirmed' AND NEW.status = 'executed')) THEN
        RAISE EXCEPTION 'RN-04: una acción pendiente no pasa de % a %', OLD.status, NEW.status
            USING ERRCODE = 'KZR04';
    ELSIF OLD.status = 'confirmed' AND NEW.resolved_at IS DISTINCT FROM OLD.resolved_at THEN
        RAISE EXCEPTION 'RN-04: la hora de la confirmación no cambia'
            USING ERRCODE = 'KZR04';
    END IF;
    RETURN NEW;
END
"""
_RESULT_CHECK = """IF (NEW.result_kind, NEW.result_id)
           IS DISTINCT FROM (OLD.result_kind, OLD.result_id)
       AND NOT (OLD.status = 'confirmed' AND NEW.status = 'executed') THEN
        RAISE EXCEPTION 'RN-04: el resultado de una acción pendiente solo se guarda al ejecutarla'
            USING ERRCODE = 'KZR04';
    END IF;"""


def _pending_actions_function(*, with_result: bool) -> str:
    body = _PENDING_ACTIONS_CHECK_UPDATE_BODY.replace(
        "%(result_check)s", _RESULT_CHECK if with_result else ""
    )
    return (
        "CREATE OR REPLACE FUNCTION public.pending_actions_check_update()\n"
        "RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$"
        f"{body}$$"
    )


_BACKFILL_FAILS_ON_MEDIAN = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.quote_lines WHERE price_source = 'history_median') THEN
        RAISE EXCEPTION 'ADR-034: hay líneas con mediana sin rango; no se inventa'
            USING ERRCODE = 'KZQ02';
    END IF;
END
$$
"""

_BACKFILL_SENT = """
UPDATE public.quote_versions v SET sent_at = v.created_at
FROM public.quotes q
WHERE q.tenant_id = v.tenant_id AND q.id = v.quote_id
  AND (q.status <> 'draft' OR v.version < (
      SELECT max(w.version) FROM public.quote_versions w
      WHERE w.tenant_id = v.tenant_id AND w.quote_id = v.quote_id))
"""

_BACKFILL_VALIDITY = f"""
UPDATE public.quote_versions SET
    validity_days = CASE
        WHEN valid_until - (created_at AT TIME ZONE '{_SPAIN}')::date
             BETWEEN 1 AND {MAX_VALIDITY_DAYS}
        THEN valid_until - (created_at AT TIME ZONE '{_SPAIN}')::date
        ELSE {DEFAULT_VALIDITY_DAYS} END
WHERE valid_until IS NOT NULL
"""

_BACKFILL_VALID_UNTIL = f"""
UPDATE public.quote_versions SET valid_until = CASE
    WHEN sent_at IS NULL THEN NULL
    ELSE (sent_at AT TIME ZONE '{_SPAIN}')::date + validity_days END
"""


def upgrade() -> None:
    _upgrade_quotes()
    _upgrade_quote_versions()
    _upgrade_quote_lines()
    op.add_column(
        "catalog_items", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True)
    )
    _create_suggestion_dismissals()
    _create_audit_events()
    _upgrade_pending_actions()


def _upgrade_quotes() -> None:
    op.add_column(
        "quotes",
        sa.Column("lock_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.create_check_constraint(op.f("ck_quotes_lock_version"), "quotes", "lock_version >= 0")
    op.create_index(
        "ix_quotes_tenant_id_sent",
        "quotes",
        ["tenant_id"],
        postgresql_where=sa.text("status = 'sent'"),
    )
    op.execute(_QUOTES_CHECK_UPDATE)
    op.execute(
        "CREATE TRIGGER quotes_check_update BEFORE UPDATE ON public.quotes "
        "FOR EACH ROW EXECUTE FUNCTION public.quotes_check_update()"
    )


def _upgrade_quote_versions() -> None:
    op.alter_column("quote_versions", "recipient_type", existing_type=sa.String(16), nullable=True)
    op.add_column(
        "quote_versions", sa.Column("subject", sa.String(MAX_SUBJECT_LENGTH), nullable=True)
    )
    op.add_column(
        "quote_versions", sa.Column("conditions", sa.String(MAX_CONDITIONS_LENGTH), nullable=True)
    )
    op.add_column(
        "quote_versions",
        sa.Column(
            "validity_days",
            sa.Integer(),
            server_default=sa.text(str(DEFAULT_VALIDITY_DAYS)),
            nullable=False,
        ),
    )
    op.add_column("quote_versions", sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True))
    op.execute(_BACKFILL_SENT)
    op.execute(_BACKFILL_VALIDITY)
    op.execute(_BACKFILL_VALID_UNTIL)
    for name, condition in _VERSION_CHECKS.items():
        op.create_check_constraint(op.f(f"ck_quote_versions_{name}"), "quote_versions", condition)
    op.execute(_VERSIONS_CHECK_CHANGE)
    op.execute(
        "CREATE TRIGGER quote_versions_check_change BEFORE UPDATE OR DELETE "
        "ON public.quote_versions "
        "FOR EACH ROW EXECUTE FUNCTION public.quote_versions_check_change()"
    )


def _upgrade_quote_lines() -> None:
    op.execute(_BACKFILL_FAILS_ON_MEDIAN)
    op.add_column("quote_lines", sa.Column("unit", sa.String(MAX_UNIT_LENGTH), nullable=True))
    for prefix in ("", "proposed_"):
        if prefix:
            op.add_column("quote_lines", sa.Column("proposed_unit_price", sa.Integer()))
            op.add_column("quote_lines", sa.Column("proposed_price_source", sa.String(16)))
            op.add_column("quote_lines", sa.Column("proposed_price_source_samples", sa.Integer()))
            op.add_column("quote_lines", sa.Column("proposed_price_source_reference_id", sa.Uuid()))
        op.add_column("quote_lines", sa.Column(f"{prefix}price_source_min", sa.Integer()))
        op.add_column("quote_lines", sa.Column(f"{prefix}price_source_max", sa.Integer()))
        op.add_column("quote_lines", sa.Column(f"{prefix}price_source_excluded", sa.Integer()))
        op.add_column(
            "quote_lines", sa.Column(f"{prefix}price_source_reference_kind", sa.String(24))
        )
    op.execute(
        "UPDATE public.quote_lines SET price_source_reference_kind = 'catalog_item' "
        "WHERE price_source = 'catalog'"
    )
    op.execute(
        "UPDATE public.quote_lines SET price_source_samples = NULL "
        "WHERE price_source <> 'history_median' AND price_source_samples IS NOT NULL"
    )
    for name, condition in _LINE_CHECKS.items():
        op.create_check_constraint(op.f(f"ck_quote_lines_{name}"), "quote_lines", condition)
    op.execute(_LINES_CHECK_SENT)
    op.execute(
        "CREATE TRIGGER quote_lines_check_sent BEFORE INSERT OR UPDATE OR DELETE "
        "ON public.quote_lines FOR EACH ROW EXECUTE FUNCTION public.quote_lines_check_sent()"
    )


def _create_suggestion_dismissals() -> None:
    table = "catalog_suggestion_dismissals"
    op.create_table(
        table,
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("concept_key", sa.Text(), nullable=False),
        # Vacía si el histórico no traía la unidad: vale para todas.
        sa.Column("unit_key", sa.Text(), nullable=False),
        sa.Column("dismissed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("concept_key <> ''", name=op.f(f"ck_{table}_concept_key")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f(f"fk_{table}_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("tenant_id", "concept_key", "unit_key", name=op.f(f"pk_{table}")),
    )
    op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON public.{table} "
        f"USING (tenant_id = {_CURRENT_TENANT}) WITH CHECK (tenant_id = {_CURRENT_TENANT})"
    )
    op.execute(f"GRANT SELECT, INSERT ON public.{table} TO {APP_ROLE}")


def _create_audit_events() -> None:
    op.create_table(
        "audit_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor", sa.String(16), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("subject_kind", sa.String(16), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint(f"actor IN {_ACTORS}", name=op.f("ck_audit_events_actor")),
        sa.CheckConstraint(
            "(actor = 'system') = (user_id IS NULL)", name=op.f("ck_audit_events_system_user")
        ),
        sa.CheckConstraint(
            f"event_type IN {_EVENT_TYPES}", name=op.f("ck_audit_events_event_type")
        ),
        sa.CheckConstraint("subject_kind = 'quote'", name=op.f("ck_audit_events_subject_kind")),
        sa.CheckConstraint(
            "jsonb_typeof(details) = 'object'", name=op.f("ck_audit_events_details")
        ),
        # Con una propuesta confirmada, el evento la cita; con los otros actores, no.
        sa.CheckConstraint(
            "(actor = 'agent_confirmed') = (details ? 'pending_action_id')",
            name=op.f("ck_audit_events_pending_action"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_audit_events_tenant_id_tenants")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_audit_events_user_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_events")),
    )
    op.create_index(
        "ix_audit_events_tenant_id_subject_id",
        "audit_events",
        ["tenant_id", "subject_id", "occurred_at"],
    )
    op.execute("ALTER TABLE public.audit_events ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON public.audit_events "
        f"USING (tenant_id = {_CURRENT_TENANT}) WITH CHECK (tenant_id = {_CURRENT_TENANT})"
    )
    op.execute(f"GRANT SELECT, INSERT ON public.audit_events TO {APP_ROLE}")
    op.execute(_AUDIT_EVENTS_APPEND_ONLY)
    op.execute(
        "CREATE TRIGGER audit_events_append_only BEFORE UPDATE OR DELETE ON public.audit_events "
        "FOR EACH ROW EXECUTE FUNCTION public.audit_events_append_only()"
    )
    op.execute(
        "CREATE TRIGGER audit_events_reject_truncate BEFORE TRUNCATE ON public.audit_events "
        "FOR EACH STATEMENT EXECUTE FUNCTION public.audit_events_append_only()"
    )


def _upgrade_pending_actions() -> None:
    op.add_column("pending_actions", sa.Column("result_kind", sa.String(16), nullable=True))
    op.add_column("pending_actions", sa.Column("result_id", sa.Uuid(), nullable=True))
    for name, condition in _PENDING_ACTION_CHECKS.items():
        op.create_check_constraint(op.f(f"ck_pending_actions_{name}"), "pending_actions", condition)
    op.execute(_pending_actions_function(with_result=True))
    op.execute(f"GRANT UPDATE (result_kind, result_id) ON public.pending_actions TO {APP_ROLE}")


# ------------------------------------------------------------------ downgrade

# Una versión de borrador sin destinatario no cabe en la 0018: no se inventa.
_DOWNGRADE_FAILS_ON_MISSING_RECIPIENT = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.quote_versions WHERE recipient_type IS NULL) THEN
        RAISE EXCEPTION 'ADR-034: hay versiones sin destinatario; la 0018 no las admite'
            USING ERRCODE = 'KZQ02';
    END IF;
END
$$
"""

_DOWNGRADE_VALID_UNTIL = """
UPDATE public.quote_versions SET valid_until =
    (created_at AT TIME ZONE 'Europe/Madrid')::date + validity_days
WHERE valid_until IS NULL
"""


def downgrade() -> None:
    op.execute(_DOWNGRADE_FAILS_ON_MISSING_RECIPIENT)
    # pending_actions
    op.execute(f"REVOKE UPDATE (result_kind, result_id) ON public.pending_actions FROM {APP_ROLE}")
    op.execute(_pending_actions_function(with_result=False))
    for name in _PENDING_ACTION_CHECKS:
        op.drop_constraint(op.f(f"ck_pending_actions_{name}"), "pending_actions", type_="check")
    op.drop_column("pending_actions", "result_id")
    op.drop_column("pending_actions", "result_kind")
    # audit_events: la política, el índice y los triggers se van con la tabla.
    op.execute(f"REVOKE ALL ON public.audit_events FROM {APP_ROLE}")
    op.drop_table("audit_events")
    op.execute("DROP FUNCTION public.audit_events_append_only()")
    op.execute(f"REVOKE ALL ON public.catalog_suggestion_dismissals FROM {APP_ROLE}")
    op.drop_table("catalog_suggestion_dismissals")
    op.drop_column("catalog_items", "archived_at")
    # quote_lines
    op.execute("DROP TRIGGER quote_lines_check_sent ON public.quote_lines")
    op.execute("DROP FUNCTION public.quote_lines_check_sent()")
    for name in _LINE_CHECKS:
        op.drop_constraint(op.f(f"ck_quote_lines_{name}"), "quote_lines", type_="check")
    for column in (
        "unit",
        "price_source_min",
        "price_source_max",
        "price_source_excluded",
        "price_source_reference_kind",
        "proposed_unit_price",
        "proposed_price_source",
        "proposed_price_source_samples",
        "proposed_price_source_min",
        "proposed_price_source_max",
        "proposed_price_source_excluded",
        "proposed_price_source_reference_id",
        "proposed_price_source_reference_kind",
    ):
        op.drop_column("quote_lines", column)
    # quote_versions: la validez vuelve a ser una fecha, también en los borradores.
    op.execute("DROP TRIGGER quote_versions_check_change ON public.quote_versions")
    op.execute("DROP FUNCTION public.quote_versions_check_change()")
    for name in _VERSION_CHECKS:
        op.drop_constraint(op.f(f"ck_quote_versions_{name}"), "quote_versions", type_="check")
    op.execute(_DOWNGRADE_VALID_UNTIL)
    for column in ("sent_at", "validity_days", "conditions", "subject"):
        op.drop_column("quote_versions", column)
    op.alter_column("quote_versions", "recipient_type", existing_type=sa.String(16), nullable=False)
    # quotes
    op.execute("DROP TRIGGER quotes_check_update ON public.quotes")
    op.execute("DROP FUNCTION public.quotes_check_update()")
    op.drop_index("ix_quotes_tenant_id_sent", table_name="quotes")
    op.drop_constraint(op.f("ck_quotes_lock_version"), "quotes", type_="check")
    op.drop_column("quotes", "lock_version")
