"""Objeto de valor Party: emisor o destinatario tal como figuran en una factura.

La factura emitida guarda una copia de nombre, NIF y domicilio, no solo el id
del cliente: si el cliente cambia de nombre o de domicilio después, la factura
emitida no puede cambiar con él (RN-F-02). El registro de facturación lleva
nombre y NIF (RN-F-07); el domicilio va en la factura (RN-F-06, art. 6 del RD
1619/2012).

RN-F-06 se comprueba en un solo sitio por dato: aquí los de las partes
(``missing_issuer_data`` y ``missing_recipient_data``) y en ``Invoice`` los de
la propia factura. ``invoice.missing_to_issue`` junta las tres listas para la
pantalla de confirmación y para la emisión.
"""

from dataclasses import dataclass
from typing import Self

from kapataz.domain.aeat_limits import MAX_PARTY_NAME_LENGTH
from kapataz.domain.billing.errors import InvalidInvoiceError, MissingIssueDataError
from kapataz.domain.customers.model import MAX_ADDRESS_LENGTH, Customer, is_valid_address
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.redaction import masked_repr, name_repr
from kapataz.domain.settings.professional import Professional
from kapataz.domain.text import is_trimmed


@dataclass(frozen=True, slots=True)
class Party:
    """Emisor o destinatario completo: nombre, NIF y domicilio (RN-F-06).

    Solo existe con los tres datos, así que una factura emitida no puede
    quedarse sin ninguno. Lo que falta se dice antes de construirla, con los
    códigos de ``MissingIssueDataError``. El domicilio sigue las reglas del
    nombre, con un límite de ``MAX_ADDRESS_LENGTH`` (250), porque la AEAT no
    fija ninguno.
    """

    name: str
    tax_id: TaxId
    address: str

    def __post_init__(self) -> None:
        if not is_trimmed(self.name):
            raise InvalidInvoiceError("El nombre o razón social no puede estar vacío.")
        if len(self.name) > MAX_PARTY_NAME_LENGTH:
            msg = f"El nombre o razón social admite {MAX_PARTY_NAME_LENGTH} caracteres."
            raise InvalidInvoiceError(msg)
        if not is_valid_address(self.address):
            msg = f"El domicilio no puede estar vacío y admite {MAX_ADDRESS_LENGTH} caracteres."
            raise InvalidInvoiceError(msg)

    def __repr__(self) -> str:
        # Política común de ``domain.redaction``; el NIF se oculta en su ``TaxId``.
        return masked_repr(self, name=name_repr, address=name_repr)

    @classmethod
    def recipient_from(cls, customer: Customer) -> Self:
        """Destinatario de una factura completa: exige NIF español y domicilio (RN-F-06)."""
        if customer.tax_id is None or customer.address is None:
            raise MissingIssueDataError(missing_recipient_data(customer))
        return cls(customer.name, customer.tax_id, customer.address)

    @classmethod
    def issuer_from(cls, professional: Professional | None) -> Self:
        """Emisor de la factura: los datos del profesional con NIF y domicilio (RN-F-06)."""
        if professional is None or professional.tax_id is None or professional.address is None:
            raise MissingIssueDataError(missing_issuer_data(professional))
        return cls(professional.name, professional.tax_id, professional.address)


def missing_recipient_data(customer: Customer) -> tuple[str, ...]:
    """Datos del destinatario que faltan para emitir (códigos de ``MissingIssueDataError``)."""
    missing: list[str] = []
    if customer.tax_id is None:
        missing.append("recipient_tax_id")
    if customer.address is None:
        missing.append("recipient_address")
    return tuple(missing)


def missing_issuer_data(professional: Professional | None) -> tuple[str, ...]:
    """Datos del emisor que faltan para emitir. Sin datos del profesional, faltan todos."""
    if professional is None:
        return ("issuer_name", "issuer_tax_id", "issuer_address")
    missing: list[str] = []
    if professional.tax_id is None:
        missing.append("issuer_tax_id")
    if professional.address is None:
        missing.append("issuer_address")
    return tuple(missing)
