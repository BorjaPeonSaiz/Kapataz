"""Contacto y cobro del profesional: nombre comercial, teléfono, email e IBAN (RF-CF-01).

Revision ID: 0009_contacto_del_profesional
Revises: 0008_uso_de_ia
Create Date: 2026-11-24

- **Cuatro columnas nuevas en ``professional``**, todas con NULL: el asistente
  de primer arranque las rellena cuando el profesional quiere, y ninguna es
  obligatoria para emitir (RN-F-06). Las filas que ya existen quedan con NULL.
- **Se guardan normalizadas** por su objeto de valor del dominio y los
  ``CHECK`` repiten esa forma: nombre comercial sin vacíos ni espacios en los
  extremos; teléfono en E.164 (los españoles, nueve cifras tras el +34);
  email en minúsculas y sin espacios, como ``users.email``; IBAN en
  mayúsculas, sin separadores y de 15 a 34 caracteres. El control mod 97 del
  IBAN y la longitud de cada país los comprueba el dominio (``Iban``).
- **Aislamiento y permisos sin cambios (ADR-024):** la política
  ``tenant_isolation`` es de la tabla y los permisos de ``kapataz_app``
  (``SELECT, INSERT, UPDATE``) se dieron sobre la tabla entera, así que
  cubren las columnas nuevas. Sin índices: se lee siempre por la clave
  primaria (``tenant_id``).
- La vuelta atrás borra las columnas y, con ellas, los datos que tuvieran.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009_contacto_del_profesional"
down_revision: str | Sequence[str] | None = "0008_uso_de_ia"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "professional"
_COLUMNS = (
    ("trade_name", 120),
    ("phone", 16),
    ("email", 254),
    ("iban", 34),
)
_CHECKS = (
    ("ck_professional_trade_name_not_blank", "trade_name = btrim(trade_name) AND trade_name <> ''"),
    (
        "ck_professional_phone_e164",
        (
            r"phone ~ '^\+[1-9][0-9]{7,14}$' "
            r"AND (phone NOT LIKE '+34%' OR phone ~ '^\+34[4-9][0-9]{8}$')"
        ),
    ),
    (
        "ck_professional_email_normalized",
        (
            r"email = lower(btrim(email)) "
            r"AND email ~ '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:].]+$'"
        ),
    ),
    ("ck_professional_iban_normalized", "iban ~ '^[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}$'"),
)


def upgrade() -> None:
    for column, length in _COLUMNS:
        op.add_column(_TABLE, sa.Column(column, sa.String(length=length), nullable=True))
    for name, condition in _CHECKS:
        op.create_check_constraint(op.f(name), _TABLE, condition)


def downgrade() -> None:
    for name, _ in reversed(_CHECKS):
        op.drop_constraint(op.f(name), _TABLE, type_="check")
    for column, _ in reversed(_COLUMNS):
        op.drop_column(_TABLE, column)
