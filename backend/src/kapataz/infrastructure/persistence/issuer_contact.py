"""La copia del contacto y del cobro del emisor, igual en facturas y presupuestos (D11)."""

from typing import Any

from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.billing.party import IssuerContact
from kapataz.domain.settings.iban import Iban
from kapataz.domain.settings.phone_number import PhoneNumber
from kapataz.infrastructure.persistence.tables import InvoiceRow, QuoteVersionRow


def contact_values(contact: IssuerContact | None) -> dict[str, Any]:
    return {
        "issuer_trade_name": None if contact is None else contact.trade_name,
        "issuer_phone": None if contact is None else _text(contact.phone),
        "issuer_email": None if contact is None else _text(contact.email),
        "issuer_iban": None if contact is None else _text(contact.iban),
    }


def to_contact(row: InvoiceRow | QuoteVersionRow) -> IssuerContact | None:
    columns = (row.issuer_trade_name, row.issuer_phone, row.issuer_email, row.issuer_iban)
    if all(value is None for value in columns):
        return None
    trade_name, phone, email, iban = columns
    return IssuerContact(
        trade_name=trade_name,
        phone=None if phone is None else PhoneNumber(phone),
        email=None if email is None else EmailAddress(email),
        iban=None if iban is None else Iban(iban),
    )


def _text(value: PhoneNumber | EmailAddress | Iban | None) -> str | None:
    return None if value is None else str(value)
