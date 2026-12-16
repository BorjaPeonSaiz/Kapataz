"""Base de datos del Bloque 8, facturas (fase 2.1; ADR-024, ADR-033, ADR-035 y ADR-037).

Revision ID: 0021_facturas
Revises: 0020_fragmentos_de_presupuestos
Create Date: 2026-12-16

Reúne los cambios de esquema de la propuesta 02 (D1 a D12, aprobadas por Borja
el 16/12/2026). Ninguna factura emitida ni versión enviada cambia: sus
columnas nuevas quedan vacías.

- **``professional``** (D2, D4): plazo de pago, serie de las facturas y
  ``lock_version``. ``R`` y ``P`` están reservadas (rectificativas y
  presupuestos). Las demostraciones ya cargadas pasan a la serie ``FK``, la
  que usa ``seed_demo``: su histórico ocupa las otras.
- **``customers.lock_version``** (D3): bloqueo optimista al editar.
- **``sessions.in_demo``** (E1): la sesión trabaja en la cuenta del usuario o
  en su espacio de demostración. El id del espacio no se guarda: se deriva.
- **Usuario de la cuenta padre** (S7-05). En la demostración actúa un usuario
  de la cuenta padre. ``conversations`` y ``agent_runs`` apuntaban al usuario
  con su cuenta, así que el chat fallaba allí. Ahora apuntan solo a ``users``,
  y el trigger ``check_user_of_account`` (``KZA02``) exige que el usuario sea
  de la cuenta de la fila o de su cuenta padre. El mismo trigger vigila
  ``audit_events`` y ``payment_voids``.
- **``audit_events``**: los eventos de la facturación y el sujeto ``invoice``.
- **Destinatario ``rented_dwelling``** (ADR-033): la vivienda alquilada como
  vivienda habitual, en presupuestos y facturas.
- **``invoices``**: ``lock_version`` y la copia del contacto y del IBAN del
  emisor (D11). Un borrador no la lleva. **``invoice_lines.unit``**.
- **``quote_versions``**: la copia de las partes al enviar (D11). Una versión
  sin enviar no la lleva.
- **``payments.kind``** y **``payment_voids``** (ADR-037): devoluciones y
  anulaciones, de solo inserción para la app. ``KZF10`` rechaza un movimiento
  sobre una factura que no está emitida; lo lanza la misma función que vigila
  las demás referencias fiscales (``invoice_reference_is_issued``, 0003).

**Vuelta atrás.** Falla si ya hay algo que el esquema anterior no sabe
guardar (un evento de facturación, una devolución, una anulación o un
destinatario ``rented_dwelling``): quitar la columna convertiría una
devolución en un cobro. Sí borra las conversaciones de las demostraciones, que
antes no podían existir, y suelta al usuario de sus trazas.

Funciones con ``search_path = pg_catalog, pg_temp`` y tablas con su esquema (0013).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021_facturas"
down_revision: str | Sequence[str] | None = "0020_fragmentos_de_presupuestos"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "kapataz_app"
_CURRENT_TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"

# Professional del dominio: MAX_PAYMENT_DAYS, DEFAULT_PAYMENT_DAYS y la serie por defecto.
MAX_PAYMENT_DAYS = 365
DEFAULT_PAYMENT_DAYS = 30
DEFAULT_SERIES = "F"
DEMO_SERIES = "FK"
MAX_UNIT_LENGTH = 20

_QUOTE_EVENTS = (
    "quote_created",
    "quote_version_created",
    "quote_sent",
    "quote_accepted",
    "quote_rejected",
    "quote_expired",
)
_BILLING_EVENTS = (
    "invoice_draft_created",
    "invoice_draft_deleted",
    "invoice_issued",
    "corrective_issued",
    "payment_registered",
    "refund_registered",
    "payment_voided",
    "quote_billing_closed",
)
_RECIPIENTS = ("private", "community", "business")
_NEW_RECIPIENT = "rented_dwelling"

# Contacto y cobro del emisor, y las partes enteras: longitudes de ``professional``.
_ISSUER_CONTACT = (
    ("issuer_trade_name", 120),
    ("issuer_phone", 16),
    ("issuer_email", 254),
    ("issuer_iban", 34),
)
_PARTIES = (
    ("issuer_name", 120),
    ("issuer_tax_id", 9),
    ("issuer_address", 250),
    *_ISSUER_CONTACT,
    ("recipient_name", 120),
    ("recipient_tax_id", 9),
    ("recipient_address", 250),
)

_USER_TABLES = ("conversations", "agent_runs", "audit_events", "payment_voids")

_HEADER = "RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS"

# S7-05. ``tenants`` tiene RLS: la app solo ve la cuenta fijada, que es la de
# la fila, y de ella sale el padre. Con otra cuenta no encuentra nada y falla.
_CHECK_USER_OF_ACCOUNT = f"""
CREATE FUNCTION public.check_user_of_account() {_HEADER} $$
BEGIN
    IF NEW.user_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM public.tenants t
        JOIN public.users u ON u.tenant_id IN (t.id, t.parent_tenant_id)
        WHERE t.id = NEW.tenant_id AND u.id = NEW.user_id
    ) THEN
        RAISE EXCEPTION 'S7-05: el usuario de % no es de la cuenta ni de su cuenta padre',
            TG_TABLE_NAME USING ERRCODE = 'KZA02';
    END IF;
    RETURN NULL;
END
$$
"""

_DOWNGRADE_GUARD = f"""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.audit_events
               WHERE event_type = ANY (ARRAY[{", ".join(f"'{e}'" for e in _BILLING_EVENTS)}]))
       OR EXISTS (SELECT 1 FROM public.payments WHERE kind <> 'payment')
       OR EXISTS (SELECT 1 FROM public.payment_voids)
       OR EXISTS (SELECT 1 FROM public.quote_versions WHERE recipient_type = '{_NEW_RECIPIENT}')
       OR EXISTS (SELECT 1 FROM public.invoices WHERE recipient_type = '{_NEW_RECIPIENT}') THEN
        RAISE EXCEPTION 'La 0021 no se deshace: hay datos de facturación que se perderían'
            USING ERRCODE = 'KZF00';
    END IF;
END
$$
"""


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


def _add_lock_version(table: str) -> None:
    op.add_column(
        table,
        sa.Column("lock_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.create_check_constraint(op.f(f"ck_{table}_lock_version"), table, "lock_version >= 0")


def _drop_lock_version(table: str) -> None:
    op.drop_constraint(op.f(f"ck_{table}_lock_version"), table, type_="check")
    op.drop_column(table, "lock_version")


def _replace_check(table: str, name: str, condition: str) -> None:
    op.drop_constraint(op.f(f"ck_{table}_{name}"), table, type_="check")
    op.create_check_constraint(op.f(f"ck_{table}_{name}"), table, condition)


def _set_recipients(recipients: Sequence[str]) -> None:
    allowed = _in("recipient_type", recipients)
    _replace_check("quote_versions", "recipient_type", allowed)
    _replace_check("invoices", "recipient_type", f"recipient_type IS NULL OR {allowed}")


def _set_audit_events(events: Sequence[str], subjects: Sequence[str]) -> None:
    _replace_check("audit_events", "event_type", _in("event_type", events))
    _replace_check("audit_events", "subject_kind", _in("subject_kind", subjects))


def upgrade() -> None:
    _upgrade_professional()
    _add_lock_version("customers")
    op.add_column(
        "sessions",
        sa.Column("in_demo", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    _set_recipients((*_RECIPIENTS, _NEW_RECIPIENT))
    _set_audit_events((*_QUOTE_EVENTS, *_BILLING_EVENTS), ("quote", "invoice"))
    _upgrade_documents()
    _upgrade_payments()
    _upgrade_users()


def _upgrade_professional() -> None:
    op.add_column(
        "professional",
        sa.Column(
            "payment_days",
            sa.Integer(),
            server_default=sa.text(str(DEFAULT_PAYMENT_DAYS)),
            nullable=False,
        ),
    )
    op.add_column(
        "professional",
        sa.Column(
            "invoice_series",
            sa.String(length=10),
            server_default=sa.text(f"'{DEFAULT_SERIES}'"),
            nullable=False,
        ),
    )
    op.execute(
        f"UPDATE public.professional p SET invoice_series = '{DEMO_SERIES}' "
        "FROM public.tenants t WHERE t.id = p.tenant_id AND t.kind = 'demo'"
    )
    op.create_check_constraint(
        op.f("ck_professional_payment_days"),
        "professional",
        f"payment_days BETWEEN 0 AND {MAX_PAYMENT_DAYS}",
    )
    op.create_check_constraint(
        op.f("ck_professional_invoice_series"),
        "professional",
        "invoice_series ~ '^[A-Z][A-Z0-9]{0,9}$' AND invoice_series NOT IN ('P', 'R')",
    )
    _add_lock_version("professional")


def _upgrade_documents() -> None:
    _add_lock_version("invoices")
    for column, length in _ISSUER_CONTACT:
        op.add_column("invoices", sa.Column(column, sa.String(length=length), nullable=True))
    contact = ", ".join(column for column, _ in _ISSUER_CONTACT)
    op.create_check_constraint(
        op.f("ck_invoices_issuer_contact"),
        "invoices",
        f"status = 'issued' OR num_nonnulls({contact}) = 0",
    )
    op.add_column(
        "invoice_lines", sa.Column("unit", sa.String(length=MAX_UNIT_LENGTH), nullable=True)
    )
    op.create_check_constraint(
        op.f("ck_invoice_lines_unit"),
        "invoice_lines",
        f"unit IS NULL OR (char_length(unit) BETWEEN 1 AND {MAX_UNIT_LENGTH} "
        "AND unit = btrim(unit) AND unit !~ '[[:cntrl:]]')",
    )
    for column, length in _PARTIES:
        op.add_column("quote_versions", sa.Column(column, sa.String(length=length), nullable=True))
    parties = ", ".join(column for column, _ in _PARTIES)
    op.create_check_constraint(
        op.f("ck_quote_versions_sent_parties"),
        "quote_versions",
        f"sent_at IS NOT NULL OR num_nonnulls({parties}) = 0",
    )


def _upgrade_payments() -> None:
    op.add_column(
        "payments",
        sa.Column("kind", sa.String(length=8), server_default=sa.text("'payment'"), nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_payments_kind"), "payments", _in("kind", ("payment", "refund"))
    )
    op.create_unique_constraint("uq_payments_tenant_id_id", "payments", ["tenant_id", "id"])
    op.execute(
        "CREATE TRIGGER payments_invoice_issued AFTER INSERT ON public.payments "
        "FOR EACH ROW EXECUTE FUNCTION "
        "public.invoice_reference_is_issued('invoice_id', 'RN-F-10')"
    )
    op.create_table(
        "payment_voids",
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_payment_voids_tenant_id_tenants")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "payment_id"],
            ["payments.tenant_id", "payments.id"],
            name="fk_payment_voids_payment",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_payment_voids_user_id_users")
        ),
        # Una anulación por movimiento, sin vuelta atrás (ADR-037).
        sa.PrimaryKeyConstraint("payment_id", name=op.f("pk_payment_voids")),
    )
    op.execute("ALTER TABLE public.payment_voids ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON public.payment_voids "
        f"USING (tenant_id = {_CURRENT_TENANT}) WITH CHECK (tenant_id = {_CURRENT_TENANT})"
    )
    op.execute(f"GRANT SELECT, INSERT ON public.payment_voids TO {APP_ROLE}")
    op.execute(
        "CREATE TRIGGER payment_voids_reject_truncate BEFORE TRUNCATE ON public.payment_voids "
        "FOR EACH STATEMENT EXECUTE FUNCTION public.reject_truncate_of_fiscal_table()"
    )


def _upgrade_users() -> None:
    op.drop_constraint("fk_conversations_user", "conversations", type_="foreignkey")
    op.create_foreign_key(
        "fk_conversations_user", "conversations", "users", ["user_id"], ["id"], ondelete="CASCADE"
    )
    op.drop_constraint("fk_agent_runs_user", "agent_runs", type_="foreignkey")
    op.create_foreign_key(
        "fk_agent_runs_user", "agent_runs", "users", ["user_id"], ["id"], ondelete="SET NULL"
    )
    # Solo lo usaban las dos claves compuestas.
    op.drop_constraint("uq_users_tenant_id_id", "users", type_="unique")
    op.execute(_CHECK_USER_OF_ACCOUNT)
    # AFTER, para que RLS rechace antes una fila de otra cuenta.
    for table in _USER_TABLES:
        op.execute(
            f"CREATE TRIGGER {table}_check_user AFTER INSERT OR UPDATE OF tenant_id, user_id "
            f"ON public.{table} FOR EACH ROW EXECUTE FUNCTION public.check_user_of_account()"
        )


def downgrade() -> None:
    op.execute(_DOWNGRADE_GUARD)
    _downgrade_users()
    _downgrade_payments()
    _downgrade_documents()
    _set_audit_events(_QUOTE_EVENTS, ("quote",))
    _set_recipients(_RECIPIENTS)
    op.drop_column("sessions", "in_demo")
    _drop_lock_version("customers")
    _drop_lock_version("professional")
    for name in ("invoice_series", "payment_days"):
        op.drop_constraint(op.f(f"ck_professional_{name}"), "professional", type_="check")
        op.drop_column("professional", name)


def _downgrade_users() -> None:
    for table in _USER_TABLES:
        op.execute(f"DROP TRIGGER {table}_check_user ON public.{table}")
    op.execute("DROP FUNCTION public.check_user_of_account()")
    for table, action in (
        ("conversations", "DELETE FROM public.conversations c USING public.users u WHERE"),
        ("agent_runs", "UPDATE public.agent_runs c SET user_id = NULL FROM public.users u WHERE"),
    ):
        op.execute(f"{action} u.id = c.user_id AND u.tenant_id <> c.tenant_id")
        op.drop_constraint(f"fk_{table}_user", table, type_="foreignkey")
    op.create_unique_constraint("uq_users_tenant_id_id", "users", ["tenant_id", "id"])
    op.create_foreign_key(
        "fk_conversations_user",
        "conversations",
        "users",
        ["tenant_id", "user_id"],
        ["tenant_id", "id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_agent_runs_user",
        "agent_runs",
        "users",
        ["tenant_id", "user_id"],
        ["tenant_id", "id"],
        ondelete="SET NULL (user_id)",
    )


def _downgrade_payments() -> None:
    op.execute(f"REVOKE ALL ON public.payment_voids FROM {APP_ROLE}")
    op.drop_table("payment_voids")
    op.execute("DROP TRIGGER payments_invoice_issued ON public.payments")
    op.drop_constraint("uq_payments_tenant_id_id", "payments", type_="unique")
    op.drop_constraint(op.f("ck_payments_kind"), "payments", type_="check")
    op.drop_column("payments", "kind")


def _downgrade_documents() -> None:
    op.drop_constraint(op.f("ck_quote_versions_sent_parties"), "quote_versions", type_="check")
    for column, _ in reversed(_PARTIES):
        op.drop_column("quote_versions", column)
    op.drop_constraint(op.f("ck_invoice_lines_unit"), "invoice_lines", type_="check")
    op.drop_column("invoice_lines", "unit")
    op.drop_constraint(op.f("ck_invoices_issuer_contact"), "invoices", type_="check")
    for column, _ in reversed(_ISSUER_CONTACT):
        op.drop_column("invoices", column)
    _drop_lock_version("invoices")
