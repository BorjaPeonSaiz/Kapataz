"""Texto para reclamar una factura vencida (RF-FA-14, ``docs/08`` §10.3).

Pide solo lo vencido. Lo edita y lo envía el usuario. Lleva datos personales:
no va a los logs ni a Claude.
"""

from datetime import date
from typing import Final

from kapataz.domain.billing.money import Money
from kapataz.domain.billing.numbering import DocumentNumber
from kapataz.domain.money_format import format_euros
from kapataz.domain.settings.professional import Professional

_IBAN_GROUP: Final = 4


def claim_text(
    *,
    number: DocumentNumber,
    issue_date: date,
    due_date: date,
    overdue: Money,
    professional: Professional,
) -> str:
    """El mensaje entero. Sin IBAN en «Mis datos», no dice dónde pagar."""
    iban = "" if professional.iban is None else str(professional.iban)
    account = " ".join(iban[i : i + _IBAN_GROUP] for i in range(0, len(iban), _IBAN_GROUP))
    pay_here = f"Puedes hacer la transferencia a la cuenta {account}. " if account else ""
    return (
        f"Hola: te escribo por la factura {number}, del {_day(issue_date)}, que venció el "
        f"{_day(due_date)}. Quedan {format_euros(overdue)} por pagar. {pay_here}"
        "Si ya lo has pagado, no tengas en cuenta este mensaje. Gracias. "
        f"{professional.trade_name or professional.name}"
    )


def _day(day: date) -> str:
    return day.strftime("%d/%m/%Y")
