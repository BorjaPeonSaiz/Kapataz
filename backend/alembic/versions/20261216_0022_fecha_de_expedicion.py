"""Fecha de expedición entre años y sin futuro, también en la base de datos (RN-F-04).

``series_counters_advance`` (migración 0003) solo comparaba la fecha con la
última del mismo contador, que es de una serie y un año. Con SQL directo se
podía abrir el contador de un año anterior y emitir antes de la última factura
de la serie, o emitir con fecha futura. El dominio ya lo impide
(``check_issue_date`` con la última fecha de la serie en todos los años, y la
fecha sale del ``Clock``); esto es la última barrera:

- la fecha no es anterior a la de ningún otro contador de la misma serie;
- la fecha no pasa de mañana. El margen de un día cubre la diferencia entre
  el calendario español y el de la base de datos, que va en UTC.

Los dos errores son ``KZF04``. No toca ninguna fila.

Revision ID: 0022_fecha_de_expedicion
Revises: 0021_facturas
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0022_fecha_de_expedicion"
down_revision: str | Sequence[str] | None = "0021_facturas"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_HEADER = "RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS"

_DATE_ACROSS_YEARS = """
    IF EXISTS (
        SELECT 1 FROM public.series_counters c
        WHERE c.tenant_id = NEW.tenant_id AND c.series = NEW.series AND c.year <> NEW.year
            AND c.last_issue_date > NEW.last_issue_date
    ) THEN
        RAISE EXCEPTION 'RN-F-04: hay una factura posterior de la serie en otro año.'
            USING ERRCODE = 'KZF04';
    END IF;
    IF NEW.last_issue_date > CURRENT_DATE + 1 THEN
        RAISE EXCEPTION 'RN-F-04: la fecha de expedición no puede ser futura.'
            USING ERRCODE = 'KZF04';
    END IF;
"""


def _counters_advance(extra: str) -> str:
    """El cuerpo de la 0003, con ``extra`` detrás de sus comprobaciones."""
    return f"""
CREATE OR REPLACE FUNCTION public.series_counters_advance() {_HEADER} $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.last_number <> 0 THEN
            RAISE EXCEPTION 'RN-F-01: un contador nace a cero.' USING ERRCODE = 'KZF01';
        END IF;
        RETURN NULL;
    END IF;
    IF (NEW.tenant_id, NEW.series, NEW.year) IS DISTINCT FROM (OLD.tenant_id, OLD.series, OLD.year)
    THEN
        RAISE EXCEPTION 'RN-F-01: un contador no cambia de cuenta, de serie ni de año.'
            USING ERRCODE = 'KZF01';
    END IF;
    IF (NEW.last_number, NEW.last_issue_date) IS NOT DISTINCT FROM
        (OLD.last_number, OLD.last_issue_date) THEN
        RETURN NULL;
    END IF;
    IF NEW.last_number IS DISTINCT FROM OLD.last_number + 1 THEN
        RAISE EXCEPTION 'RN-F-01: un contador solo avanza de uno en uno.'
            USING ERRCODE = 'KZF01';
    END IF;
    IF NEW.last_issue_date < OLD.last_issue_date THEN
        RAISE EXCEPTION 'RN-F-04: la fecha del último número no retrocede.'
            USING ERRCODE = 'KZF04';
    END IF;
    IF EXTRACT(YEAR FROM NEW.last_issue_date) <> NEW.year THEN
        RAISE EXCEPTION 'RN-F-01: la fecha del último número es de otro año.'
            USING ERRCODE = 'KZF01';
    END IF;{extra}
    RETURN NULL;
END;
$$
"""


def upgrade() -> None:
    op.execute(_counters_advance(_DATE_ACROSS_YEARS))


def downgrade() -> None:
    op.execute(_counters_advance(""))
