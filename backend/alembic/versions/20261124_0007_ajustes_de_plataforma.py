"""Ajustes de la plataforma: modelo de Claude y ``effort`` por ruta (RF-SA-02, ADR-005, ADR-031).

Revision ID: 0007_ajustes_de_plataforma
Revises: 0006_cola
Create Date: 2026-11-24

- **``platform_settings``**, una sola fila (``id = 1``). Es una tabla global
  de la lista cerrada de ADR-024: no lleva RLS ni ``tenant_id``.
- **Esta migración solo trae lo de la IA:** el modelo (``claude_model``) y el
  ``effort`` de cada ruta (chat, clasificación y extracción). El resto de los
  ajustes del plan (límites, tope global, plazos y ``registration_open``)
  llegan con la zona de superadministración (Bloque 10) como columnas nuevas.
- **Sin valores de partida:** la fila nace con todo a NULL. Ningún modelo se
  fija en el código: hasta que el superadministrador lo elige, la IA de la
  ingesta no se usa y el documento queda en espera con su motivo.
- **El rol de la app solo lee** (``SELECT``): ni la api ni el worker pueden
  cambiar el modelo. Lo escribe el superadministrador (RF-SA-02); hasta la
  zona del Bloque 10, con el rol propietario.
- Los ``CHECK`` acotan el nombre del modelo (letras minúsculas, cifras,
  puntos y guiones) y los niveles de ``effort`` a los de la documentación
  oficial del 24/11/2026.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_ajustes_de_plataforma"
down_revision: str | Sequence[str] | None = "0006_cola"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "kapataz_app"
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")
ROUTES = ("chat", "classification", "extraction")


def upgrade() -> None:
    levels = ", ".join(f"'{level}'" for level in EFFORT_LEVELS)
    op.create_table(
        "platform_settings",
        sa.Column("id", sa.SmallInteger, primary_key=True, autoincrement=False),
        sa.Column("claude_model", sa.Text),
        *(sa.Column(f"effort_{route}", sa.Text) for route in ROUTES),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("id = 1", name=op.f("ck_platform_settings_single_row")),
        sa.CheckConstraint(
            "claude_model ~ '^[a-z0-9][a-z0-9.-]{0,99}$'",
            name=op.f("ck_platform_settings_claude_model_format"),
        ),
        *(
            sa.CheckConstraint(
                f"effort_{route} IN ({levels})",
                name=op.f(f"ck_platform_settings_effort_{route}_level"),
            )
            for route in ROUTES
        ),
    )
    op.execute("INSERT INTO platform_settings (id) VALUES (1)")
    op.execute(f"GRANT SELECT ON platform_settings TO {APP_ROLE}")


def downgrade() -> None:
    op.execute(f"REVOKE ALL ON platform_settings FROM {APP_ROLE}")
    op.drop_table("platform_settings")
