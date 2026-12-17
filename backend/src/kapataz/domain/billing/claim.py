"""Texto para reclamar una factura vencida (RF-FA-14, ``docs/08`` §10.3).

Pide solo lo vencido. Lo edita y lo envía el usuario. Lleva datos personales:
no va a los logs ni a Claude.
"""

from datetime import date

from kapataz.domain.billing.money import Money
from kapataz.domain.billing.numbering import DocumentNumber
from kapataz.domain.money_format import format_euros
from kapataz.domain.settings.professional import Professional


def claim_text(
    *,
    number: DocumentNumber,
    issue_date: date,
    due_date: date,
    overdue: Money,
    professional: Professional,
) -> str:
    """El mensaje entero. Sin IBAN en «Mis datos», no dice dónde pagar."""
    iban = professional.iban
    pay_here = "" if iban is None else f"Puedes hacer la transferencia a la cuenta {iban.printed}. "
    return (
        f"Hola: te escribo por la factura {number}, del {_day(issue_date)}, que venció el "
        f"{_day(due_date)}. Quedan {format_euros(overdue)} por pagar. {pay_here}"
        "Si ya lo has pagado, no tengas en cuenta este mensaje. Gracias. "
        f"{professional.trade_name or professional.name}"
    )


def _day(day: date) -> str:
    return day.strftime("%d/%m/%Y")
