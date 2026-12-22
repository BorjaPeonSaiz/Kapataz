"""El saldo de las facturas en SQL, para listarlas sin leerlas una a una (ADR-037).

Repite en la base de datos ``domain.billing.balance``: qué facturas comparten
saldo, lo cobrable, lo cobrado y lo vencido. Lo usan el listado
(``SqlReceivables``) y ``pendientes_de_cobro`` (``SqlBillingQueries``).
``test_saldo_en_sql`` compara los dos caminos sobre los mismos datos; si cambia
la regla en un sitio, cambia en los dos.

Parámetros: ``:tenant`` y ``:today`` (la fecha en España). Importes en céntimos.

- ``members``: cada emitida con su grupo y, si la hay, la que la sustituye. Un
  grupo son las facturas unidas por rectificativas emitidas, en cualquier
  sentido; las que no tienen ninguna forman el suyo sin entrar en la recursión.
- ``balances``: una fila por grupo. ``carrier_id`` es la más antigua sin
  sustituir, la que lleva el saldo en el listado.
"""

from datetime import date
from typing import Any, Final

from kapataz.domain.billing.balance import InvoiceBalance
from kapataz.infrastructure.persistence.money import cents_to_money

BALANCES_CTE: Final = """
WITH RECURSIVE issued AS (
    SELECT i.id, i.issued_at, i.due_date, i.amount_due, i.guarantee_due_date,
           i.guarantee_amount, i.total_amount - i.withholding_amount AS collectible
    FROM public.invoices i
    WHERE i.tenant_id = :tenant AND i.status = 'issued'
),
links AS (
    SELECT c.corrective_invoice_id AS corrective, c.rectified_invoice_id AS rectified,
           i.correction_type
    FROM public.invoice_corrections c
    JOIN public.invoices i ON i.tenant_id = c.tenant_id AND i.id = c.corrective_invoice_id
    WHERE c.tenant_id = :tenant AND i.status = 'issued'
),
edges AS (
    SELECT corrective AS a, rectified AS b FROM links
    UNION
    SELECT rectified, corrective FROM links
),
reach (id, other) AS (
    SELECT a, a FROM edges
    UNION
    SELECT r.id, e.b FROM reach r JOIN edges e ON e.a = r.other
),
corrected AS (
    SELECT id, min(other::text)::uuid AS group_id FROM reach GROUP BY id
),
members AS (
    SELECT i.*, COALESCE(g.group_id, i.id) AS group_id,
           (SELECT l.corrective FROM links l
            WHERE l.rectified = i.id AND l.correction_type = 'substitution'
            LIMIT 1) AS substituted_by
    FROM issued i LEFT JOIN corrected g ON g.id = i.id
),
movements AS (
    SELECT m.group_id,
           SUM(CASE WHEN p.kind = 'refund' THEN -p.amount ELSE p.amount END) AS paid
    FROM public.payments p JOIN members m ON m.id = p.invoice_id
    WHERE p.tenant_id = :tenant AND NOT EXISTS (
        SELECT 1 FROM public.payment_voids v
        WHERE v.tenant_id = p.tenant_id AND v.payment_id = p.id
    )
    GROUP BY m.group_id
),
totals AS (
    SELECT m.group_id, (array_agg(m.id ORDER BY m.issued_at, m.id))[1] AS carrier_id,
           SUM(m.collectible) AS collectible, COALESCE(MAX(p.paid), 0) AS paid
    FROM members m LEFT JOIN movements p ON p.group_id = m.group_id
    WHERE m.substituted_by IS NULL
    GROUP BY m.group_id
),
tranches AS (
    SELECT t.group_id, t.due, t.amount, t.is_guarantee,
           SUM(t.amount) OVER (
               PARTITION BY t.group_id
               ORDER BY t.due DESC NULLS FIRST, t.is_guarantee DESC, t.id
               ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
           ) - t.amount AS later
    FROM (
        SELECT id, group_id, due_date AS due, amount_due AS amount, false AS is_guarantee
        FROM members WHERE substituted_by IS NULL
        UNION ALL
        SELECT id, group_id, guarantee_due_date, guarantee_amount, true
        FROM members WHERE substituted_by IS NULL
    ) t
    WHERE t.amount > 0
),
unpaid AS (
    SELECT t.group_id, t.due, t.is_guarantee,
           LEAST(t.amount, b.collectible - b.paid - t.later) AS amount
    FROM tranches t JOIN totals b ON b.group_id = t.group_id
    WHERE b.collectible - b.paid > t.later
),
due AS (
    SELECT group_id, MIN(due) AS next_due,
           SUM(amount) FILTER (WHERE due < :today) AS overdue,
           SUM(amount) FILTER (WHERE NOT is_guarantee OR due < :today) AS due_now
    FROM unpaid GROUP BY group_id
),
balances AS (
    SELECT t.group_id, t.carrier_id, t.collectible, t.paid, t.collectible - t.paid AS pending,
           COALESCE(d.overdue, 0) AS overdue, d.next_due, COALESCE(d.due_now, 0) AS due_now
    FROM totals t LEFT JOIN due d ON d.group_id = t.group_id
)
"""

# Las columnas de ``balances`` que lee ``balance_from_row``.
BALANCE_COLUMNS: Final = (
    "b.collectible AS balance_collectible, b.paid AS balance_paid, "
    "b.overdue AS balance_overdue, b.next_due AS balance_next_due, b.due_now AS balance_due_now"
)


def balance_parameters(tenant_id: object, today: date) -> dict[str, object]:
    return {"tenant": tenant_id, "today": today}


def balance_from_row(row: Any) -> InvoiceBalance:  # noqa: ANN401 - fila de SQLAlchemy
    return InvoiceBalance(
        collectible=cents_to_money(int(row.balance_collectible)),
        paid=cents_to_money(int(row.balance_paid)),
        overdue=cents_to_money(int(row.balance_overdue)),
        next_due=row.balance_next_due,
        due_now=cents_to_money(int(row.balance_due_now)),
    )
