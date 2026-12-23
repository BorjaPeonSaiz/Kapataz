"""Origen del documento y fallos de una foto (Bloque 9b, fase 3; RF-IN-01, RF-IN-10, ADR-010).

- **``source_documents.origin``:** ``pdf``, ``scan`` o ``photo``. Los documentos
  que ya hay son ``pdf``, o ``scan`` si su texto salió del OCR. Sin valor por
  defecto: la app lo dice siempre al dar de alta un documento.
- **Fallos de una foto:** ``photo_unreadable`` («Repite la foto»),
  ``photo_too_large`` y ``photo_invalid``. Solo los lleva un documento de fotos
  (``ck_source_documents_photo_failure``), y un escaneado nunca se lee con la
  capa de texto (``ck_source_documents_scan``).

Las fotos no tienen tabla: se guardan juntas en un fichero de la cuenta hasta
que el worker las convierte en el PDF del documento, y se borran al
convertirlas (RF-IN-10).

**Vuelta atrás.** Un documento de fotos pasa a ser un PDF (ya tiene su PDF si
se ha leído) y sus fallos de foto pasan a ``unreadable``. Falla si queda alguno
sin leer (``uploaded``): sus fotos aún no son un PDF y el esquema anterior no
sabría procesarlo.

Revision ID: 0029_fotos
Revises: 0028_compras
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0029_fotos"
down_revision: str | Sequence[str] | None = "0028_compras"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "source_documents"
_FAILURE_VALUES = "ck_source_documents_failure_values"
_OLD_FAILURES = (
    "'encrypted', 'unreadable', 'too_large', 'pseudonymization_failed', 'ai_unavailable', "
    "'ai_limit_reached', 'invalid_extraction', 'internal'"
)
_PHOTO_FAILURES = "'photo_unreadable', 'photo_too_large', 'photo_invalid'"
_NEW_CHECKS = {
    "ck_source_documents_origin": "origin IN ('pdf', 'scan', 'photo')",
    "ck_source_documents_photo_failure": (
        f"failure IS NULL OR failure NOT IN ({_PHOTO_FAILURES}) OR origin = 'photo'"
    ),
    "ck_source_documents_scan": "origin <> 'scan' OR text_source IS DISTINCT FROM 'pdf_text'",
}

_DOWNGRADE_GUARD = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.source_documents
               WHERE origin = 'photo' AND status = 'uploaded') THEN
        RAISE EXCEPTION 'La 0029 no se deshace: hay documentos de fotos sin leer'
            USING ERRCODE = 'KZF00';
    END IF;
END
$$
"""


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("origin", sa.String(length=8), nullable=True))
    op.execute(
        "UPDATE public.source_documents "
        "SET origin = CASE WHEN text_source = 'ocr' THEN 'scan' ELSE 'pdf' END"
    )
    op.alter_column(_TABLE, "origin", nullable=False)
    for name, condition in _NEW_CHECKS.items():
        op.create_check_constraint(op.f(name), _TABLE, condition)
    op.drop_constraint(op.f(_FAILURE_VALUES), _TABLE, type_="check")
    op.create_check_constraint(
        op.f(_FAILURE_VALUES),
        _TABLE,
        f"failure IS NULL OR failure IN ({_OLD_FAILURES}, {_PHOTO_FAILURES})",
    )


def downgrade() -> None:
    op.execute(_DOWNGRADE_GUARD)
    op.execute(
        f"UPDATE public.source_documents SET failure = 'unreadable' "
        f"WHERE failure IN ({_PHOTO_FAILURES})"
    )
    op.drop_constraint(op.f(_FAILURE_VALUES), _TABLE, type_="check")
    op.create_check_constraint(
        op.f(_FAILURE_VALUES), _TABLE, f"failure IS NULL OR failure IN ({_OLD_FAILURES})"
    )
    for name in _NEW_CHECKS:
        op.drop_constraint(op.f(name), _TABLE, type_="check")
    op.drop_column(_TABLE, "origin")
