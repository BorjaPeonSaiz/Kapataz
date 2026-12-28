"""Acceso: límite de intentos, recuperación y peticiones de registro (Bloque 10, fase 3).

Revision ID: 0034_acceso
Revises: 0033_aviso_de_ia
Create Date: 2026-12-27

ADR-025, «Precisiones del Bloque 10»:

- ``email_verifications`` pasa a ser la petición de registro: lleva el email en
  vez del usuario, porque la cuenta se crea al verificarlo (F-02, F-03). El
  email es nulo si no hay nada que enviar, y ``token_hash``, hasta que el worker
  envía el enlace. Los enlaces pendientes siguen valiendo.
- ``password_resets``: peticiones de recuperar la contraseña (RF-AC-03).
- ``auth_throttles``: contadores de intentos, con el email y la IP resumidos.

Las tres son globales, sin RLS (ADR-024, K16): se usan antes de saber de qué
cuenta se trata. ``kapataz_app`` gana ``DELETE`` sobre ellas, para la limpieza a
las 24 horas y para poner a cero los contadores.

Vuelta atrás: se borran las dos tablas nuevas y las peticiones de registro que
no tienen usuario o no se han enviado. Quien las hiciera vuelve a registrarse.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0034_acceso"
down_revision: str | Sequence[str] | None = "0033_aviso_de_ia"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_VERIFICATIONS = "email_verifications"
_PENDING = "ck_email_verifications_password_hash_pending"
_SCOPES = (
    "('login_ip', 'login_email', 'login_email_ip', 'request_ip',"
    " 'register_email', 'recovery_email')"
)


def upgrade() -> None:
    op.add_column(_VERIFICATIONS, sa.Column("email", sa.String(length=254), nullable=True))
    op.execute(
        "UPDATE public.email_verifications v SET email = u.email "
        "FROM public.users u WHERE u.id = v.user_id"
    )
    op.drop_index("ix_email_verifications_user_id", table_name=_VERIFICATIONS)
    op.drop_column(_VERIFICATIONS, "user_id")
    op.alter_column(_VERIFICATIONS, "token_hash", existing_type=sa.String(64), nullable=True)
    op.drop_constraint(op.f(_PENDING), _VERIFICATIONS, type_="check")
    op.create_check_constraint(
        op.f(_PENDING),
        _VERIFICATIONS,
        "(used_at IS NULL AND email IS NOT NULL) = (password_hash IS NOT NULL)",
    )
    op.create_check_constraint(
        op.f("ck_email_verifications_email_normalized"),
        _VERIFICATIONS,
        "email = lower(btrim(email))",
    )
    op.create_check_constraint(
        op.f("ck_email_verifications_token_needs_email"),
        _VERIFICATIONS,
        "token_hash IS NULL OR email IS NOT NULL",
    )
    op.create_index(
        "ix_email_verifications_pending_email",
        _VERIFICATIONS,
        ["email"],
        postgresql_where=sa.text("used_at IS NULL"),
    )
    op.create_index("ix_email_verifications_expires_at", _VERIFICATIONS, ["expires_at"])

    op.create_table(
        "password_resets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("token_hash", sa.String(length=64), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "token_hash IS NULL OR user_id IS NOT NULL",
            name=op.f("ck_password_resets_token_needs_user"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_password_resets_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_password_resets")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_password_resets_token_hash")),
    )
    op.create_index("ix_password_resets_user_id", "password_resets", ["user_id"])
    op.create_index("ix_password_resets_expires_at", "password_resets", ["expires_at"])

    op.create_table(
        "auth_throttles",
        sa.Column("email_hash", sa.String(length=64), nullable=False),
        sa.Column("ip_hash", sa.String(length=64), nullable=False),
        sa.Column("scope", sa.String(length=20), nullable=False),
        sa.Column("attempts", postgresql.ARRAY(sa.DateTime(timezone=True)), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(f"scope IN {_SCOPES}", name=op.f("ck_auth_throttles_scope_known")),
        sa.PrimaryKeyConstraint("email_hash", "ip_hash", "scope", name=op.f("pk_auth_throttles")),
    )
    op.create_index("ix_auth_throttles_updated_at", "auth_throttles", ["updated_at"])

    op.execute("GRANT DELETE ON public.email_verifications TO kapataz_app")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE "
        "ON public.password_resets, public.auth_throttles TO kapataz_app"
    )


def downgrade() -> None:
    op.drop_table("auth_throttles")
    op.drop_table("password_resets")
    op.execute("REVOKE DELETE ON public.email_verifications FROM kapataz_app")

    op.add_column(_VERIFICATIONS, sa.Column("user_id", sa.Uuid(), nullable=True))
    op.execute(
        "UPDATE public.email_verifications v SET user_id = u.id "
        "FROM public.users u WHERE u.email = v.email"
    )
    op.execute("DELETE FROM public.email_verifications WHERE user_id IS NULL OR token_hash IS NULL")
    op.drop_index("ix_email_verifications_expires_at", table_name=_VERIFICATIONS)
    op.drop_index("ix_email_verifications_pending_email", table_name=_VERIFICATIONS)
    op.drop_constraint(
        op.f("ck_email_verifications_token_needs_email"), _VERIFICATIONS, type_="check"
    )
    op.drop_constraint(
        op.f("ck_email_verifications_email_normalized"), _VERIFICATIONS, type_="check"
    )
    op.drop_constraint(op.f(_PENDING), _VERIFICATIONS, type_="check")
    op.drop_column(_VERIFICATIONS, "email")
    op.create_check_constraint(
        op.f(_PENDING), _VERIFICATIONS, "(used_at IS NULL) = (password_hash IS NOT NULL)"
    )
    op.alter_column(_VERIFICATIONS, "token_hash", existing_type=sa.String(64), nullable=False)
    op.alter_column(_VERIFICATIONS, "user_id", existing_type=sa.Uuid(), nullable=False)
    op.create_foreign_key(
        op.f("fk_email_verifications_user_id_users"),
        _VERIFICATIONS,
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_email_verifications_user_id", _VERIFICATIONS, ["user_id"])
