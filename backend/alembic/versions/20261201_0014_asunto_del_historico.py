"""Asunto del trabajo en el histórico importado (ADR-017, ajuste del 01/12/2026).

Revision ID: 0014_asunto_del_historico
Revises: 0013_search_path_sin_public
Create Date: 2026-12-01

Los PDF imprimen el tipo de trabajo («Trabajo:», «Obra:», «Asunto:» o
«Descripción del trabajo:», p. ej. «Reforma de baño») y la búsqueda de
trabajos parecidos del Bloque 5 lo necesita (ADR-007). Decisión 1 del
Bloque 5, aprobada por Borja el 01/12/2026.

- **``subject`` en ``historical_invoices`` y ``historical_quotes``**, con NULL:
  muchos documentos no lo imprimen, y los aprobados antes de esta migración
  quedan sin asunto. No se rellena desde sus extracciones: ninguna lo leyó.
- **``CHECK`` con la forma del dominio** (``is_subject_text``): de 1 a 200
  caracteres, sin espacios en los bordes ni dos seguidos y sin caracteres de
  control. ``varchar(200)`` ya pone el máximo; el ``CHECK`` lo repite para que
  la regla se lea entera en un sitio.
- **``extraction_fields`` no cambia:** el asunto es un campo más, con la ruta
  ``subject``. Las extracciones ya guardadas no tienen esa fila ni se les
  añade (solo se insertan y guardan cuántos campos tienen): sin fila, el
  asunto es «sin leer» (``extraction_codec``).
- **Triggers y permisos sin cambios:** el de solo lectura (``KZF08``) compara
  la fila entera salvo ``customer_id`` (``to_jsonb``), así que también protege
  la columna nueva; ``kapataz_app`` tiene ``SELECT`` e ``INSERT`` sobre las
  tablas enteras y ``UPDATE`` solo de ``customer_id``, y así sigue. Añadir una
  columna con NULL y sin valor por defecto no reescribe la tabla ni dispara
  el trigger de ``UPDATE``. Ninguna función nueva, así que ningún
  ``search_path`` que fijar (0013).
- La vuelta atrás borra las columnas y, con ellas, los asuntos guardados.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014_asunto_del_historico"
down_revision: str | Sequence[str] | None = "0013_search_path_sin_public"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("historical_invoices", "historical_quotes")
_COLUMN = "subject"
# MAX_SUBJECT_LENGTH del dominio (``domain/documents/extraction.py``).
_MAX_LENGTH = 200
_CONDITION = (
    f"char_length(subject) BETWEEN 1 AND {_MAX_LENGTH} "
    "AND subject = btrim(subject) "
    "AND strpos(subject, '  ') = 0 "
    "AND subject !~ '[[:cntrl:]]'"
)


def _check_name(table: str) -> str:
    return f"ck_{table}_subject"


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(table, sa.Column(_COLUMN, sa.String(length=_MAX_LENGTH), nullable=True))
        op.create_check_constraint(op.f(_check_name(table)), table, _CONDITION)


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.drop_constraint(op.f(_check_name(table)), table, type_="check")
        op.drop_column(table, _COLUMN)
