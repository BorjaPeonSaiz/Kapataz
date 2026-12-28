"""Sesiones abiertas y segundo factor (Bloque 10, fase 4).

Revision ID: 0035_segundo_factor
Revises: 0034_acceso
Create Date: 2026-12-28

RF-AC-02, RF-AC-04, ADR-025:

- ``users`` gana el segundo factor: el secreto cifrado, cuándo se activó, el
  último paso usado y los resúmenes de los códigos de recuperación. Son columnas
  y no otra tabla porque la lista de tablas sin RLS es cerrada (K16).
- ``login_challenges``: la sesión a medias, entre la contraseña y el código.
  Global, sin RLS, como ``sessions`` (K16). La fila se borra al usarla.
- ``sessions``: el nombre del navegador y el del sistema (K7).
- ``auth_throttles``: dos ámbitos más, el del dispositivo conocido (S10-32) y el
  de los códigos.
- ``platform_audit_events``: registro de lo que hace el operador, solo de
  inserción. ``kapataz_app`` no puede leerlo ni escribir en él: la función
  ``remove_second_factor`` quita el segundo factor y lo apunta a la vez (K6). La
  fase 5 añade el superadministrador, con su propio rol.

Vuelta atrás: quien tuviera segundo factor se queda sin él, y se pierde el
registro del operador. Los contadores de los ámbitos nuevos se borran.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0035_segundo_factor"
down_revision: str | Sequence[str] | None = "0034_acceso"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_SCOPES = (
    "('login_ip', 'login_email', 'login_email_ip', 'request_ip',"
    " 'register_email', 'recovery_email')"
)
_SCOPES = (
    "('login_ip', 'login_email', 'login_email_ip', 'login_device', 'second_factor',"
    " 'second_factor_alert',"
    " 'request_ip', 'register_email', 'recovery_email')"
)
_SCOPE_CHECK = "ck_auth_throttles_scope_known"
_REMOVE = "public.remove_second_factor(uuid)"


def upgrade() -> None:
    op.add_column("users", sa.Column("second_factor_secret", sa.LargeBinary(), nullable=True))
    op.add_column(
        "users",
        sa.Column("second_factor_activated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("users", sa.Column("second_factor_last_step", sa.BigInteger(), nullable=True))
    op.add_column(
        "users",
        sa.Column(
            "recovery_code_hashes",
            postgresql.ARRAY(sa.String(length=64)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        op.f("ck_users_second_factor_active"),
        "users",
        "(second_factor_activated_at IS NULL) = (second_factor_last_step IS NULL) "
        "AND (second_factor_activated_at IS NULL OR second_factor_secret IS NOT NULL)",
    )
    op.create_check_constraint(
        op.f("ck_users_recovery_codes"),
        "users",
        "cardinality(recovery_code_hashes) <= 10 "
        "AND (second_factor_activated_at IS NOT NULL OR recovery_code_hashes = '{}')",
    )

    op.create_table(
        "login_challenges",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("failures", sa.SmallInteger(), nullable=False),
        sa.CheckConstraint("failures BETWEEN 0 AND 4", name=op.f("ck_login_challenges_failures")),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_login_challenges_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_login_challenges")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_login_challenges_token_hash")),
    )
    op.create_index("ix_login_challenges_user_id", "login_challenges", ["user_id"])
    op.create_index("ix_login_challenges_expires_at", "login_challenges", ["expires_at"])
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.login_challenges TO kapataz_app")

    op.add_column("sessions", sa.Column("browser", sa.String(length=40), nullable=True))
    op.add_column("sessions", sa.Column("system", sa.String(length=40), nullable=True))

    op.drop_constraint(op.f(_SCOPE_CHECK), "auth_throttles", type_="check")
    op.create_check_constraint(op.f(_SCOPE_CHECK), "auth_throttles", f"scope IN {_SCOPES}")

    _create_platform_audit()


def _create_platform_audit() -> None:
    op.create_table(
        "platform_audit_events",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("action", sa.String(length=40), nullable=False),
        # Sin clave foránea: el registro se queda aunque se borre la cuenta.
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "action IN ('second_factor_removed')",
            name=op.f("ck_platform_audit_events_action_known"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_platform_audit_events")),
    )
    op.execute(
        """
CREATE FUNCTION public.platform_audit_events_append_only()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    RAISE EXCEPTION 'platform_audit_events es de solo inserción' USING ERRCODE = 'KZA01';
END;
$$"""
    )
    op.execute(
        "CREATE TRIGGER platform_audit_events_append_only "
        "BEFORE UPDATE OR DELETE ON public.platform_audit_events "
        "FOR EACH ROW EXECUTE FUNCTION public.platform_audit_events_append_only()"
    )
    op.execute(
        "CREATE TRIGGER platform_audit_events_reject_truncate "
        "BEFORE TRUNCATE ON public.platform_audit_events "
        "FOR EACH STATEMENT EXECUTE FUNCTION public.platform_audit_events_append_only()"
    )
    op.execute("REVOKE ALL ON public.platform_audit_events FROM PUBLIC, kapataz_app")
    # Con los permisos del propietario: lo quita y lo apunta aquí a la vez.
    op.execute(
        """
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
    )
    op.execute(f"REVOKE ALL ON FUNCTION {_REMOVE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {_REMOVE} TO kapataz_app")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {_REMOVE}")
    op.drop_table("platform_audit_events")
    op.execute("DROP FUNCTION public.platform_audit_events_append_only()")

    op.execute(
        "DELETE FROM public.auth_throttles "
        "WHERE scope IN ('login_device', 'second_factor', 'second_factor_alert')"
    )
    op.drop_constraint(op.f(_SCOPE_CHECK), "auth_throttles", type_="check")
    op.create_check_constraint(op.f(_SCOPE_CHECK), "auth_throttles", f"scope IN {_OLD_SCOPES}")

    op.drop_column("sessions", "system")
    op.drop_column("sessions", "browser")
    op.drop_table("login_challenges")

    op.drop_constraint(op.f("ck_users_recovery_codes"), "users", type_="check")
    op.drop_constraint(op.f("ck_users_second_factor_active"), "users", type_="check")
    for column in (
        "recovery_code_hashes",
        "second_factor_last_step",
        "second_factor_activated_at",
        "second_factor_secret",
    ):
        op.drop_column("users", column)
