"""Lo común a los PDF de presupuestos y facturas (RF-PR-06, RF-FA-07, ADR-010)."""

from dataclasses import dataclass, field
from typing import Final

from kapataz.application.ports.pdf_render import DocumentParty
from kapataz.application.ports.persistence import UnitOfWork
from kapataz.domain.accounts.model import TenantId, TenantKind
from kapataz.domain.billing.party import IssuerContact, Party, PartyCopy
from kapataz.domain.billing.quantity import Percentage
from kapataz.domain.settings.phone_number import PhoneNumber

_SPANISH_PREFIX: Final = "+34"


@dataclass(frozen=True, slots=True)
class RenderedPdf:
    """``filename`` es el número del documento: sin datos del cliente."""

    filename: str = field(repr=False)
    content: bytes = field(repr=False)


def document_party(party: Party | PartyCopy, contact: IssuerContact | None = None) -> DocumentParty:
    phone = None if contact is None else contact.phone
    email = None if contact is None else contact.email
    return DocumentParty(
        name=party.name,
        tax_id=None if party.tax_id is None else party.tax_id.value,
        address=party.address,
        trade_name=None if contact is None else contact.trade_name,
        phone=None if phone is None else _phone(phone),
        email=None if email is None else email.value,
    )


def printed_discount(discount: Percentage | None) -> Percentage | None:
    """Un descuento del 0 % no se imprime."""
    return None if discount is None or discount.is_zero() else discount


def _phone(phone: PhoneNumber) -> str:
    """«600 000 000» si es español; si no, tal como se guarda."""
    if not phone.value.startswith(_SPANISH_PREFIX):
        return phone.value
    digits = phone.value.removeprefix(_SPANISH_PREFIX)
    return f"{digits[:3]} {digits[3:6]} {digits[6:]}"


async def is_demo_space(uow: UnitOfWork, tenant_id: TenantId) -> bool:
    tenant = await uow.accounts.get_tenant(tenant_id)
    return tenant is not None and tenant.kind is TenantKind.DEMO
