"""Agente: conversaciones, trazas, acciones pendientes y tope global de uso (Bloque 6).

Revision ID: 0017_agente
Revises: 0016_tareas_atascadas
Create Date: 2026-12-04

Fase 2.0 del Bloque 6, con las decisiones de Borja del 04/12/2026 (ADR-018,
ADR-019, ADR-028 y ADR-030, «Precisiones del Bloque 6»).

- **``conversations``** y **``conversation_messages``**: el texto real de la
  conversación, con RLS, para mostrarla y para reconstruir en cada turno la
  tabla de equivalencias, que nunca se guarda (ADR-030). Cada mensaje lleva
  ``created_at`` para la retención de 90 días (índice ``(tenant_id,
  created_at)``). Una conversación es de un usuario: clave ``(tenant_id,
  user_id)`` hacia ``users`` con ``ON DELETE CASCADE`` (ver más abajo). La
  respuesta del asistente apunta a la traza de su turno (RF-CO-07).
- **``agent_runs``**: un turno del agente. Cuenta, usuario, conversación,
  ruta, horas, versión y huella del prompt de sistema, modelo, ``effort``,
  iteraciones y resultado (``AgentRunOutcome``). Sin ningún texto. La traza
  sobrevive a la conversación: si se borra, se suelta (``SET NULL`` solo de
  esa columna) y sigue sirviendo para medir coste y calidad.
- **``agent_steps``**: cada llamada del modelo a una herramienta: nombre (uno
  del catálogo o ``desconocida``), si se permitió (lista blanca del turno,
  ADR-019), si sus parámetros eran válidos, si el resultado fue sospechoso,
  los parámetros sin texto libre (``traced_arguments``), filas y duración.
  **Ningún texto, ningún resultado y ninguna tabla de equivalencias.** Lo
  vigilan tres ``CHECK``: la herramienta es del catálogo, los parámetros son
  un objeto plano de escalares y sus cadenas solo pueden ser un UUID, una
  fecha, un número decimal o un valor de lista cerrada en minúsculas (el
  mismo patrón que ``TRACEABLE_STRING`` del dominio). Una llamada no
  permitida o no válida no guarda parámetros.
- **``pending_actions``**: la propuesta de una herramienta de escritura
  (ADR-018). Solo de las cuatro de escritura. El contenido es el JSON
  canónico que firma el dominio, en ``text`` y no en ``jsonb``, para que no
  cambie ni un byte al guardarlo; un ``CHECK`` exige que la huella sea su
  SHA-256 y otro que la caducidad no pase de 30 minutos. Los estados y sus
  horas se atan con ``CHECK`` y el trigger ``pending_actions_check_update``
  (``KZR04``) deja el contenido inmutable y solo permite pendiente →
  confirmada → ejecutada y pendiente → descartada o caducada: **una sola
  ejecución**, aunque el código se equivoque.
- **``global_ai_usage(period_start, pending_since)``** (ADR-028, tope global):
  suma el uso de todas las cuentas desde el inicio de un mes, que RLS impide
  sumar al rol de la app. ``SECURITY DEFINER`` con ``search_path`` fijo,
  propiedad de ``kapataz_owner``, ``EXECUTE`` retirado a ``PUBLIC`` y dado
  solo a ``kapataz_app``. Devuelve una fila con cinco sumas y nada más: ni
  cuentas, ni filas, ni un parámetro con el que elegir una cuenta. El periodo
  tiene que ser el inicio de un mes natural en la hora de España (como
  ``usage_month_start``), o falla con ``KZU28``: no sirve para mirar ventanas
  cortas. Lo que queda es inherente a cualquier total global: pidiéndolo
  muchas veces se ve cuánto gasta la plataforma en conjunto, nunca quién.
  Las horas las pasa la aplicación desde su ``Clock`` (ADR-001), igual que en
  el límite por cuenta.

Usuario de la conversación (decisión de diseño de esta migración): la clave
compuesta ``(tenant_id, user_id)`` hacia ``users`` asegura que el usuario es
de la misma cuenta. ``users`` es una tabla global sin RLS, así que se le añade
``UNIQUE (tenant_id, id)``. Con la cuenta fijada por RLS en la fila que se
inserta, la clave no dice nada de los usuarios de otra cuenta.

Aislamiento (ADR-024): ``tenant_id``, la política ``tenant_isolation`` sin
``FORCE`` y claves compuestas ``(tenant_id, …)`` en las cinco tablas.

Permisos de ``kapataz_app`` (mínimo privilegio):

- ``conversations``: ``SELECT``, ``INSERT``, ``DELETE`` y ``UPDATE
  (last_message_at)``. El usuario puede borrar una conversación, y la
  retención borra las viejas; sus mensajes y propuestas caen en cascada.
- ``conversation_messages``: ``SELECT``, ``INSERT`` y ``DELETE`` (retención).
- ``agent_runs``: ``SELECT``, ``INSERT`` y ``UPDATE`` de las columnas que
  cierran el turno. Sin ``DELETE``.
- ``agent_steps``: ``SELECT`` e ``INSERT``.
- ``pending_actions``: ``SELECT``, ``INSERT`` y ``UPDATE (status,
  resolved_at, executed_at)``. Sin ``DELETE``.

Funciones nuevas con ``search_path = pg_catalog, pg_temp`` y tablas con su
esquema (0013).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0017_agente"
down_revision: str | Sequence[str] | None = "0016_tareas_atascadas"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "kapataz_app"
_CURRENT_TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"

# Orden de borrado inverso al de creación.
_TABLES = (
    "conversations",
    "agent_runs",
    "conversation_messages",
    "agent_steps",
    "pending_actions",
)
_GRANTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "conversations": ("SELECT, INSERT, DELETE", ("last_message_at",)),
    "conversation_messages": ("SELECT, INSERT, DELETE", ()),
    "agent_runs": ("SELECT, INSERT", ("model", "effort", "iterations", "outcome", "finished_at")),
    "agent_steps": ("SELECT, INSERT", ()),
    "pending_actions": ("SELECT, INSERT", ("status", "resolved_at", "executed_at")),
}

_READ_TOOLS = (
    "buscar_clientes",
    "total_facturado",
    "ranking_clientes",
    "precio_habitual",
    "listar_facturas",
    "listar_presupuestos",
    "pendientes_de_cobro",
    "buscar_trabajos_similares",
)
_WRITE_TOOLS = (
    "proponer_presupuesto",
    "proponer_factura",
    "proponer_cobro",
    "proponer_rectificativa",
)
_OUTCOMES = (
    "ok",
    "max_iteraciones",
    "limite",
    "no_disponible",
    "seudonimizacion",
    "refusal",
    "cortada",
)
_STATUSES = ("pending", "confirmed", "executed", "discarded", "expired")
_EFFORTS = ("low", "medium", "high", "xhigh", "max")
# Tope de iteraciones que admite la tabla; el del bucle es 6 por defecto (§4.6).
MAX_ITERATIONS = 50
# Mensajes: el del usuario, el tope de la API del chat; el del asistente, holgado.
MAX_USER_MESSAGE = 4000
MAX_MESSAGE = 20000
# PendingAction: MAX_PAYLOAD_LENGTH del dominio.
MAX_PAYLOAD = 32000
# Cadenas que admite la traza: TRACEABLE_STRING del dominio.
_TRACEABLE_STRING = (
    "^([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    "|[0-9]{4}-[0-9]{2}-[0-9]{2}"
    "|-?[0-9]{1,12}([.][0-9]{1,4})?"
    "|[a-z][a-z0-9_]{0,31})$"
)


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(f"'{value}'" for value in values)})"


def upgrade() -> None:
    op.create_unique_constraint("uq_users_tenant_id_id", "users", ["tenant_id", "id"])
    _create_conversations()
    _create_agent_runs()
    _create_conversation_messages()
    _create_agent_steps()
    _create_pending_actions()
    for table, (privileges, columns) in _GRANTS.items():
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON public.{table} "
            f"USING (tenant_id = {_CURRENT_TENANT}) "
            f"WITH CHECK (tenant_id = {_CURRENT_TENANT})"
        )
        op.execute(f"GRANT {privileges} ON public.{table} TO {APP_ROLE}")
        if columns:
            op.execute(f"GRANT UPDATE ({', '.join(columns)}) ON public.{table} TO {APP_ROLE}")
    op.execute(_PENDING_ACTIONS_CHECK_UPDATE)
    op.execute(
        "CREATE TRIGGER pending_actions_check_update BEFORE UPDATE ON public.pending_actions "
        "FOR EACH ROW EXECUTE FUNCTION public.pending_actions_check_update()"
    )
    op.execute(_GLOBAL_AI_USAGE)
    op.execute(f"REVOKE ALL ON FUNCTION {_GLOBAL_AI_USAGE_SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {_GLOBAL_AI_USAGE_SIGNATURE} TO {APP_ROLE}")


def _create_conversations() -> None:
    op.create_table(
        "conversations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "last_message_at >= created_at", name=op.f("ck_conversations_last_message_at")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_conversations_tenant_id_tenants")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_conversations_user",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversations")),
        sa.UniqueConstraint("tenant_id", "id", name="uq_conversations_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id", "id", "user_id", name="uq_conversations_tenant_id_id_user_id"
        ),
    )
    # Las conversaciones de un usuario, de la más reciente a la más vieja.
    op.create_index(
        "ix_conversations_tenant_id_user_id_last_message_at",
        "conversations",
        ["tenant_id", "user_id", "last_message_at"],
    )


def _create_agent_runs() -> None:
    op.create_table(
        "agent_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("route", sa.String(length=16), nullable=False),
        sa.Column("prompt_version", sa.String(length=64), nullable=False),
        sa.Column("prompt_hash", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=100), nullable=True),
        sa.Column("effort", sa.String(length=16), nullable=True),
        sa.Column("iterations", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("outcome", sa.String(length=24), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("route IN ('chat')", name=op.f("ck_agent_runs_route")),
        sa.CheckConstraint(
            "prompt_version ~ '^[a-z0-9][a-z0-9._-]{0,63}$'",
            name=op.f("ck_agent_runs_prompt_version"),
        ),
        sa.CheckConstraint(
            "prompt_hash ~ '^[0-9a-f]{64}$'", name=op.f("ck_agent_runs_prompt_hash")
        ),
        # El mismo formato que platform_settings.claude_model (0007).
        sa.CheckConstraint(
            "model ~ '^[a-z0-9][a-z0-9.-]{0,99}$'", name=op.f("ck_agent_runs_model")
        ),
        sa.CheckConstraint(_in("effort", _EFFORTS), name=op.f("ck_agent_runs_effort")),
        sa.CheckConstraint(
            f"iterations BETWEEN 0 AND {MAX_ITERATIONS}", name=op.f("ck_agent_runs_iterations")
        ),
        sa.CheckConstraint(_in("outcome", _OUTCOMES), name=op.f("ck_agent_runs_outcome")),
        sa.CheckConstraint(
            "(outcome IS NULL) = (finished_at IS NULL) "
            "AND (finished_at IS NULL OR finished_at >= started_at)",
            name=op.f("ck_agent_runs_finished"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_agent_runs_tenant_id_tenants")
        ),
        # La traza sobrevive a la conversación y al usuario: solo se sueltan.
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id", "user_id"],
            ["conversations.tenant_id", "conversations.id", "conversations.user_id"],
            name="fk_agent_runs_conversation",
            ondelete="SET NULL (conversation_id)",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_agent_runs_user",
            ondelete="SET NULL (user_id)",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_runs")),
        sa.UniqueConstraint("tenant_id", "id", name="uq_agent_runs_tenant_id_id"),
    )
    op.create_index("ix_agent_runs_tenant_id_started_at", "agent_runs", ["tenant_id", "started_at"])
    op.create_index(
        "ix_agent_runs_tenant_id_conversation_id",
        "agent_runs",
        ["tenant_id", "conversation_id", "user_id"],
    )
    op.create_index("ix_agent_runs_tenant_id_user_id", "agent_runs", ["tenant_id", "user_id"])


def _create_conversation_messages() -> None:
    op.create_table(
        "conversation_messages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("agent_run_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("position >= 0", name=op.f("ck_conversation_messages_position")),
        sa.CheckConstraint(
            "role IN ('user', 'assistant')", name=op.f("ck_conversation_messages_role")
        ),
        sa.CheckConstraint(
            f"char_length(content) <= {MAX_MESSAGE} AND content ~ '[^[:space:]]' "
            f"AND (role = 'assistant' OR char_length(content) <= {MAX_USER_MESSAGE})",
            name=op.f("ck_conversation_messages_content"),
        ),
        # Solo la respuesta del asistente sale de un turno del agente.
        sa.CheckConstraint(
            "role = 'assistant' OR agent_run_id IS NULL",
            name=op.f("ck_conversation_messages_agent_run"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_conversation_messages_tenant_id_tenants"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_conversation_messages_conversation",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "agent_run_id"],
            ["agent_runs.tenant_id", "agent_runs.id"],
            name="fk_conversation_messages_agent_run",
            ondelete="SET NULL (agent_run_id)",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversation_messages")),
        sa.UniqueConstraint(
            "tenant_id", "conversation_id", "position", name="uq_conversation_messages_position"
        ),
    )
    # Retención de 90 días: se buscan los mensajes viejos de la cuenta.
    op.create_index(
        "ix_conversation_messages_tenant_id_created_at",
        "conversation_messages",
        ["tenant_id", "created_at"],
    )
    op.create_index(
        "ix_conversation_messages_tenant_id_agent_run_id",
        "conversation_messages",
        ["tenant_id", "agent_run_id"],
    )


def _create_agent_steps() -> None:
    op.create_table(
        "agent_steps",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("agent_run_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("iteration", sa.SmallInteger(), nullable=False),
        sa.Column("tool", sa.String(length=64), nullable=False),
        sa.Column("allowed", sa.Boolean(), nullable=False),
        sa.Column("valid", sa.Boolean(), nullable=True),
        sa.Column("suspicious", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "parameters",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("row_count", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("position >= 0", name=op.f("ck_agent_steps_position")),
        sa.CheckConstraint(
            f"iteration BETWEEN 1 AND {MAX_ITERATIONS}", name=op.f("ck_agent_steps_iteration")
        ),
        sa.CheckConstraint(
            _in("tool", (*_READ_TOOLS, *_WRITE_TOOLS, "desconocida")),
            name=op.f("ck_agent_steps_tool"),
        ),
        # Lo no permitido no se valida; solo lo válido tiene resultado.
        sa.CheckConstraint(
            "(allowed OR valid IS NULL) AND (tool <> 'desconocida' OR NOT allowed) "
            "AND (NOT suspicious OR valid IS TRUE) AND (row_count IS NULL OR valid IS TRUE)",
            name=op.f("ck_agent_steps_outcome"),
        ),
        sa.CheckConstraint(
            "row_count >= 0 AND duration_ms >= 0", name=op.f("ck_agent_steps_not_negative")
        ),
        # Ningún texto en la traza: un objeto plano de escalares cuyas cadenas
        # son identificadores, fechas, números o valores de lista cerrada.
        sa.CheckConstraint(
            "jsonb_typeof(parameters) = 'object' "
            "AND octet_length(parameters::text) <= 2000 "
            "AND (valid IS TRUE OR parameters = '{}'::jsonb) "
            "AND NOT jsonb_path_exists(parameters, "
            '\'strict $.* ? (@.type() == "object" || @.type() == "array")\') '
            "AND NOT jsonb_path_exists(parameters, "
            "'strict $.keyvalue() ? (!(@.key like_regex \"^[a-z][a-z0-9_]{0,63}$\"))') "
            "AND NOT jsonb_path_exists(parameters, "
            f'\'strict $.* ? (@.type() == "string" && !(@ like_regex "{_TRACEABLE_STRING}"))\')',
            name=op.f("ck_agent_steps_parameters"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_agent_steps_tenant_id_tenants")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "agent_run_id"],
            ["agent_runs.tenant_id", "agent_runs.id"],
            name="fk_agent_steps_agent_run",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_steps")),
        sa.UniqueConstraint(
            "tenant_id", "agent_run_id", "position", name="uq_agent_steps_position"
        ),
    )


def _create_pending_actions() -> None:
    op.create_table(
        "pending_actions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("agent_run_id", sa.Uuid(), nullable=True),
        sa.Column("tool", sa.String(length=64), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("signature", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(_in("tool", _WRITE_TOOLS), name=op.f("ck_pending_actions_tool")),
        sa.CheckConstraint(
            f"char_length(payload) <= {MAX_PAYLOAD} AND payload IS JSON OBJECT",
            name=op.f("ck_pending_actions_payload"),
        ),
        sa.CheckConstraint(
            "content_hash = encode(sha256(convert_to(payload, 'UTF8')), 'hex')",
            name=op.f("ck_pending_actions_content_hash"),
        ),
        sa.CheckConstraint(
            "signature ~ '^[0-9a-f]{64}$'", name=op.f("ck_pending_actions_signature")
        ),
        sa.CheckConstraint(_in("status", _STATUSES), name=op.f("ck_pending_actions_status")),
        sa.CheckConstraint(
            "expires_at > created_at AND expires_at <= created_at + interval '30 minutes'",
            name=op.f("ck_pending_actions_expires_at"),
        ),
        sa.CheckConstraint(
            "(status = 'pending') = (resolved_at IS NULL) "
            "AND (status = 'executed') = (executed_at IS NOT NULL) "
            "AND (resolved_at IS NULL OR resolved_at >= created_at) "
            "AND (status = 'expired') = COALESCE(resolved_at >= expires_at, false) "
            "AND (executed_at IS NULL OR executed_at >= resolved_at)",
            name=op.f("ck_pending_actions_status_times"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_pending_actions_tenant_id_tenants")
        ),
        # Ligada a la conversación y a su usuario (ADR-018): la clave incluye los dos.
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id", "user_id"],
            ["conversations.tenant_id", "conversations.id", "conversations.user_id"],
            name="fk_pending_actions_conversation",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "agent_run_id"],
            ["agent_runs.tenant_id", "agent_runs.id"],
            name="fk_pending_actions_agent_run",
            ondelete="SET NULL (agent_run_id)",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pending_actions")),
    )
    op.create_index(
        "ix_pending_actions_tenant_id_conversation_id",
        "pending_actions",
        ["tenant_id", "conversation_id", "user_id"],
    )
    op.create_index(
        "ix_pending_actions_tenant_id_agent_run_id",
        "pending_actions",
        ["tenant_id", "agent_run_id"],
    )


# BEFORE: también para el propietario, y antes de que la fila cambie.
_PENDING_ACTIONS_CHECK_UPDATE = """
CREATE FUNCTION public.pending_actions_check_update()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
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
$$
"""

_GLOBAL_AI_USAGE_SIGNATURE = (
    "public.global_ai_usage(timestamp with time zone, timestamp with time zone)"
)

# Mismas sumas que SqlAiUsageRepository.totals_since, sin filtrar por cuenta.
# Las columnas de ai_usage van con alias: los nombres de salida de RETURNS
# TABLE son variables de plpgsql y chocarían con las columnas sin calificar.
_GLOBAL_AI_USAGE = """
CREATE FUNCTION public.global_ai_usage(period_start timestamptz, pending_since timestamptz)
RETURNS TABLE (
    input_tokens bigint,
    output_tokens bigint,
    cache_creation_input_tokens bigint,
    cache_read_input_tokens bigint,
    reserved_tokens bigint
)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF period_start IS NULL OR pending_since IS NULL
       OR period_start <> (date_trunc('month', period_start AT TIME ZONE 'Europe/Madrid')
                           AT TIME ZONE 'Europe/Madrid') THEN
        RAISE EXCEPTION 'ADR-028: el uso global se pide desde el inicio de un mes natural'
            USING ERRCODE = 'KZU28';
    END IF;
    RETURN QUERY
    SELECT coalesce(sum(u.input_tokens), 0)::bigint,
           coalesce(sum(u.output_tokens), 0)::bigint,
           coalesce(sum(u.cache_creation_input_tokens), 0)::bigint,
           coalesce(sum(u.cache_read_input_tokens), 0)::bigint,
           coalesce(sum(u.reserved_tokens) FILTER (
               WHERE u.status = 'pending' AND u.started_at >= pending_since), 0)::bigint
      FROM public.ai_usage AS u
     WHERE u.started_at >= period_start;
END
$$
"""


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {_GLOBAL_AI_USAGE_SIGNATURE}")
    # Las políticas, los índices y el trigger se van con sus tablas.
    for table in _GRANTS:
        op.execute(f"REVOKE ALL ON public.{table} FROM {APP_ROLE}")
    for table in reversed(_TABLES):
        op.drop_table(table)
    op.execute("DROP FUNCTION public.pending_actions_check_update()")
    op.drop_constraint("uq_users_tenant_id_id", "users", type_="unique")
