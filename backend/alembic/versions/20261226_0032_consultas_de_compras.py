"""Las consultas de compras del agente en la traza (Bloque 9b, fase 6; ADR-036).

``agent_steps.tool`` solo admite las herramientas del catálogo (0017): suma
``buscar_proveedores``, ``total_comprado`` y ``precio_de_coste``.

La vuelta atrás borra las llamadas a esas tres, que la versión anterior no
conoce. Las que dieron un resultado sospechoso se quedan, a nombre de otra
consulta y sin parámetros: son las que impiden proponer nada en el resto de la
conversación (ADR-019, S6-06).

Revision ID: 0032_consultas_de_compras
Revises: 0031_posible_duplicado
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0032_consultas_de_compras"
down_revision: str | Sequence[str] | None = "0031_posible_duplicado"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BEFORE = (
    "buscar_clientes",
    "total_facturado",
    "ranking_clientes",
    "precio_habitual",
    "listar_facturas",
    "listar_presupuestos",
    "pendientes_de_cobro",
    "buscar_trabajos_similares",
    "proponer_presupuesto",
    "proponer_factura",
    "proponer_cobro",
    "proponer_rectificativa",
    "desconocida",
)
_ADDED = ("buscar_proveedores", "total_comprado", "precio_de_coste")
_NAME = "ck_agent_steps_tool"


def _replace_check(tools: Sequence[str]) -> None:
    op.drop_constraint(op.f(_NAME), "agent_steps", type_="check")
    op.create_check_constraint(op.f(_NAME), "agent_steps", sa.column("tool").in_(tools))


def upgrade() -> None:
    _replace_check((*_BEFORE, *_ADDED))


def downgrade() -> None:
    steps = sa.table(
        "agent_steps",
        sa.column("tool"),
        sa.column("suspicious"),
        sa.column("parameters", postgresql.JSONB),
        schema="public",
    )
    added = steps.c.tool.in_(_ADDED)
    op.execute(sa.delete(steps).where(added, steps.c.suspicious.is_not(True)))
    op.execute(sa.update(steps).where(added).values(tool="listar_facturas", parameters={}))
    _replace_check(_BEFORE)
