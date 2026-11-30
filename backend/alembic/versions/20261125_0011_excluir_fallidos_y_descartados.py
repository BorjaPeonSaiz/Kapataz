"""Excluir también documentos fallidos o descartados (RN-08; Borja, 25/11/2026).

Revision ID: 0011_excluir_fallidos
Revises: 0010_listado_de_documentos
Create Date: 2026-11-25

Hasta ahora solo se excluía un documento en revisión o aprobado, así que un
fallo definitivo (PDF cifrado, ilegible o demasiado grande) no se podía ni
reintentar ni apartar. Ahora un ``failed`` o un ``discarded`` también pasan a
``excluded``, y el excluido conserva lo que traía para volver a ese estado al
reabrirlo: su extracción, su motivo de fallo o su descarte, y solo uno de los
tres. Los ``CHECK`` de la 0005 que ataban esas columnas a un único estado se
sustituyen por los que repiten los invariantes nuevos de ``SourceDocument``:

- ``ck_source_documents_discarded``: ``discarded_as`` va siempre con la clase
  «otro»; un descartado lo lleva, y fuera de ``discarded`` solo lo conserva un
  excluido.
- ``ck_source_documents_failed``: igual con ``failure`` y ``failed``.
- ``ck_source_documents_extraction``: en revisión y aprobado hay extracción
  vigente; fuera de ellos solo la conserva un excluido.
- ``ck_source_documents_text_source``: un excluido que falló puede no haber
  llegado a leerse, como un ``failed``.
- ``ck_source_documents_excluded`` (nuevo): un excluido conserva exactamente
  una de las tres cosas.

El histórico no cambia: el trigger de RN-08 de la 0005 sigue exigiendo que
solo un aprobado lo tenga, y un fallido o un descartado nunca lo tuvieron.
Sin cambios de permisos ni de RLS.

Vuelta atrás: el esquema de la 0010 no sabe guardar un fallido o un descartado
excluidos, así que antes de restaurar los ``CHECK`` se reabren (vuelven a
``failed`` o a ``discarded`` con su motivo, como haría ``reopen``). Es lo único
que se pierde: la decisión de apartarlos.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011_excluir_fallidos"
down_revision: str | Sequence[str] | None = "0010_listado_de_documentos"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "source_documents"
# Trigger de restricción de la 0005 (aprobado si y solo si tiene histórico).
_HISTORICAL_TRIGGER = "public.source_documents_historical_consistent"
_EXTRACTED = "'needs_review', 'ready', 'approved'"

_CHECKS: dict[str, str] = {
    "ck_source_documents_discarded": (
        "(discarded_as IS NOT NULL) = (kind IS NOT DISTINCT FROM 'otro') "
        "AND (status <> 'discarded' OR discarded_as IS NOT NULL) "
        "AND (discarded_as IS NULL OR status IN ('discarded', 'excluded'))"
    ),
    "ck_source_documents_failed": (
        "(status <> 'failed' OR failure IS NOT NULL) "
        "AND (failure IS NULL OR status IN ('failed', 'excluded'))"
    ),
    "ck_source_documents_extraction": (
        f"(status NOT IN ({_EXTRACTED}) OR current_extraction_id IS NOT NULL) "
        f"AND (current_extraction_id IS NULL OR status IN ({_EXTRACTED}, 'excluded'))"
    ),
    "ck_source_documents_text_source": (
        "(status = 'uploaded' AND text_source IS NULL) OR status = 'failed' "
        "OR (status = 'excluded' AND failure IS NOT NULL) "
        f"OR (status IN ('read', 'discarded', 'excluded', {_EXTRACTED}) "
        "AND text_source IS NOT NULL)"
    ),
}
_NEW_CHECK = "ck_source_documents_excluded"
_NEW_CHECK_CONDITION = (
    "status <> 'excluded' OR num_nonnulls(current_extraction_id, failure, discarded_as) = 1"
)

# Los de la 0005, tal cual, para la vuelta atrás.
_WITH_EXTRACTION_0005 = f"{_EXTRACTED}, 'excluded'"
_CHECKS_0005: dict[str, str] = {
    "ck_source_documents_discarded": (
        "(status = 'discarded') = (discarded_as IS NOT NULL) "
        "AND (status = 'discarded') = (kind IS NOT DISTINCT FROM 'otro')"
    ),
    "ck_source_documents_failed": "(status = 'failed') = (failure IS NOT NULL)",
    "ck_source_documents_extraction": (
        f"(status IN ({_WITH_EXTRACTION_0005})) = (current_extraction_id IS NOT NULL)"
    ),
    "ck_source_documents_text_source": (
        "(status = 'uploaded' AND text_source IS NULL) OR status = 'failed' "
        f"OR (status IN ('read', 'discarded', {_WITH_EXTRACTION_0005}) "
        "AND text_source IS NOT NULL)"
    ),
}


def _replace_checks(checks: dict[str, str]) -> None:
    for name, condition in checks.items():
        op.drop_constraint(op.f(name), _TABLE, type_="check")
        op.create_check_constraint(op.f(name), _TABLE, condition)


def upgrade() -> None:
    _replace_checks(_CHECKS)
    op.create_check_constraint(op.f(_NEW_CHECK), _TABLE, _NEW_CHECK_CONDITION)


def downgrade() -> None:
    op.drop_constraint(op.f(_NEW_CHECK), _TABLE, type_="check")
    op.execute(
        "UPDATE public.source_documents SET status = 'failed' "
        "WHERE status = 'excluded' AND failure IS NOT NULL"
    )
    op.execute(
        "UPDATE public.source_documents SET status = 'discarded' "
        "WHERE status = 'excluded' AND discarded_as IS NOT NULL"
    )
    # El cambio de estado deja pendiente el trigger diferido de RN-08 (0005), y
    # PostgreSQL no altera una tabla con eventos pendientes: se comprueba ya y
    # vuelve a diferirse, como nace, para el resto de la transacción.
    op.execute(f"SET CONSTRAINTS {_HISTORICAL_TRIGGER} IMMEDIATE")
    op.execute(f"SET CONSTRAINTS {_HISTORICAL_TRIGGER} DEFERRED")
    _replace_checks(_CHECKS_0005)
