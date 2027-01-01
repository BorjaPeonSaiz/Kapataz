"""Aviso al superadministrador de los códigos fallados (Bloque 10, fase 6).

Revision ID: 0040_aviso_al_superadministrador
Revises: 0039_carga_de_la_demostracion
Create Date: 2027-01-01

S10-39. ``auth_throttles`` admite un ámbito más, ``platform_alert``: cuenta los códigos fallados con
la contraseña buena, para avisar por email cada cinco. No bloquea a nadie.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0040_aviso_al_superadministrador"
down_revision: str | Sequence[str] | None = "0039_carga_de_la_demostracion"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_SCOPES = (
    "('login_ip', 'login_email', 'login_email_ip', 'login_device', 'second_factor',"
    " 'second_factor_alert', 'request_ip', 'register_email', 'recovery_email',"
    " 'platform_ip', 'platform_email', 'platform_email_ip', 'platform_code')"
)
_SCOPES = _OLD_SCOPES.replace("'platform_code')", "'platform_code', 'platform_alert')")
_SCOPE_CHECK = "ck_auth_throttles_scope_known"


def upgrade() -> None:
    op.drop_constraint(op.f(_SCOPE_CHECK), "auth_throttles", type_="check")
    op.create_check_constraint(op.f(_SCOPE_CHECK), "auth_throttles", f"scope IN {_SCOPES}")


def downgrade() -> None:
    op.execute("DELETE FROM public.auth_throttles WHERE scope = 'platform_alert'")
    op.drop_constraint(op.f(_SCOPE_CHECK), "auth_throttles", type_="check")
    op.create_check_constraint(op.f(_SCOPE_CHECK), "auth_throttles", f"scope IN {_OLD_SCOPES}")
