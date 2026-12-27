"""Qué versión del aviso de IA aceptó cada usuario y cuándo (RNF-01; Bloque 10, fase 2).

``users.ai_notice_version`` y ``users.ai_notice_accepted_at``, las dos o
ninguna. Quien ya usaba la IA no ha aceptado nada: lo verá la próxima vez.

La vuelta atrás borra las aceptaciones.

Revision ID: 0033_aviso_de_ia
Revises: 0032_consultas_de_compras
Create Date: 2026-12-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0033_aviso_de_ia"
down_revision: str | Sequence[str] | None = "0032_consultas_de_compras"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECK = "ck_users_ai_notice"


def upgrade() -> None:
    op.add_column("users", sa.Column("ai_notice_version", sa.String(length=32), nullable=True))
    op.add_column(
        "users", sa.Column("ai_notice_accepted_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_check_constraint(
        op.f(_CHECK), "users", "(ai_notice_version IS NULL) = (ai_notice_accepted_at IS NULL)"
    )


def downgrade() -> None:
    op.drop_constraint(op.f(_CHECK), "users", type_="check")
    op.drop_column("users", "ai_notice_accepted_at")
    op.drop_column("users", "ai_notice_version")
