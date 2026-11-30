"""Contraseña del registro en el enlace de verificación (F-02, ADR-025).

Revision ID: 0012_contrasena_verificacion
Revises: 0011_excluir_fallidos
Create Date: 2026-11-30

Secuestro previo de cuenta (F-02): alguien registraba el email de otra persona
con su propia contraseña; la dueña del email, al registrarse después, recibía
un enlace nuevo, pero verificar activaba la cuenta con la contraseña del
primero. Ahora cada enlace guarda el hash de la contraseña del registro que lo
pidió y verificar la aplica.

- ``email_verifications.password_hash`` (texto, admite nulos): lo lleva un
  enlace pendiente; al usarlo o descartarlo se borra, para no guardar copias
  de un hash que ya no sirve.
- ``ck_email_verifications_password_hash_pending``: pendiente si y solo si
  lleva contraseña.
- Los enlaces pendientes de antes de esta migración no tienen contraseña y son
  justo el hueco de F-02: se borran. Quien los tuviera vuelve a registrarse y
  recibe otro. Los ya usados se quedan como estaban.

Sin cambios de permisos: ``kapataz_app`` ya tiene ``SELECT, INSERT, UPDATE``
sobre la tabla (0001), que es global y sin RLS (ADR-024).

Vuelta atrás: se quitan la restricción y la columna. Los enlaces pendientes
siguen sirviendo, pero ya sin contraseña: vuelven a verificar con la del
usuario, como antes.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012_contrasena_verificacion"
down_revision: str | Sequence[str] | None = "0011_excluir_fallidos"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "email_verifications"
_CHECK = "ck_email_verifications_password_hash_pending"


def upgrade() -> None:
    op.execute("DELETE FROM public.email_verifications WHERE used_at IS NULL")
    op.add_column(_TABLE, sa.Column("password_hash", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f(_CHECK), _TABLE, "(used_at IS NULL) = (password_hash IS NOT NULL)"
    )


def downgrade() -> None:
    op.drop_constraint(op.f(_CHECK), _TABLE, type_="check")
    op.drop_column(_TABLE, "password_hash")
