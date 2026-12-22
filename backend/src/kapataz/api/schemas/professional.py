"""Esquemas de «Mis datos» (``docs/08`` §4). No exponen el agregado del dominio (ADR-002)."""

from pydantic import BaseModel, ConfigDict, Field

from kapataz.application.use_cases.professional.common import ProfessionalView
from kapataz.application.use_cases.professional.save_professional import ProfessionalData
from kapataz.domain.accounts.email_address import MAX_EMAIL_LENGTH, EmailAddress
from kapataz.domain.aeat_limits import MAX_PARTY_NAME_LENGTH
from kapataz.domain.billing.numbering import Series
from kapataz.domain.customers.model import MAX_ADDRESS_LENGTH
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.settings.iban import MAX_IBAN_LENGTH, Iban
from kapataz.domain.settings.phone_number import PhoneNumber
from kapataz.domain.settings.professional import (
    DEFAULT_PAYMENT_DAYS,
    MAX_PAYMENT_DAYS,
    MAX_TRADE_NAME_LENGTH,
)

# Con sitio para los espacios, puntos y guiones que la gente escribe.
_MAX_TYPED_TAX_ID = 20
_MAX_TYPED_PHONE = 30
_MAX_TYPED_IBAN = MAX_IBAN_LENGTH * 2
_MAX_TYPED_SERIES = 20


class SeriesClashOut(BaseModel):
    """La serie parece la de las facturas importadas de este año (D4)."""

    example: str = Field(description="Un número impreso del histórico que coincide.")
    proposed_series: str | None = Field(description="Una serie libre, si se encuentra.")


class ProfessionalOut(BaseModel):
    name: str | None = Field(description="`null` si todavía no se ha guardado nada.")
    trade_name: str | None
    tax_id: str | None
    address: str | None
    phone: str | None
    email: str | None
    iban: str | None
    payment_days: int
    invoice_series: str
    lock_version: int = Field(description="0 si todavía no se ha guardado nada.")
    tax_id_locked: bool = Field(description="Hay facturas emitidas con este NIF.")
    series_locked: bool = Field(description="La serie ya tiene facturas de este año.")
    next_number: str = Field(description="El número que tendría la próxima factura.")
    series_clash: SeriesClashOut | None


class ProfessionalIn(BaseModel):
    """Se guarda todo a la vez, con botón. Solo el nombre es obligatorio."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=MAX_PARTY_NAME_LENGTH)
    trade_name: str | None = Field(max_length=MAX_TRADE_NAME_LENGTH)
    tax_id: str | None = Field(max_length=_MAX_TYPED_TAX_ID)
    address: str | None = Field(max_length=MAX_ADDRESS_LENGTH)
    phone: str | None = Field(max_length=_MAX_TYPED_PHONE)
    email: str | None = Field(max_length=MAX_EMAIL_LENGTH)
    iban: str | None = Field(max_length=_MAX_TYPED_IBAN)
    payment_days: int = Field(ge=0, le=MAX_PAYMENT_DAYS)
    invoice_series: str = Field(min_length=1, max_length=_MAX_TYPED_SERIES)
    lock_version: int = Field(ge=0, description="El `lock_version` que se leyó.")


def professional_data(body: ProfessionalIn) -> ProfessionalData:
    """Los objetos de valor rechazan lo que no vale, cada uno con su problema (422)."""
    tax_id, phone = _typed(body.tax_id), _typed(body.phone)
    email, iban = _typed(body.email), _typed(body.iban)
    return ProfessionalData(
        name=body.name.strip(),
        trade_name=_typed(body.trade_name),
        tax_id=None if tax_id is None else TaxId.parse(tax_id),
        address=_typed(body.address),
        phone=None if phone is None else PhoneNumber.parse(phone),
        email=None if email is None else EmailAddress.parse(email),
        iban=None if iban is None else Iban.parse(iban),
        payment_days=body.payment_days,
        invoice_series=Series(body.invoice_series.strip().upper()),
    )


def _typed(text: str | None) -> str | None:
    """Un campo en blanco es un dato que no se ha dado."""
    return None if text is None else text.strip() or None


def professional_out(view: ProfessionalView) -> ProfessionalOut:
    saved = view.professional
    return ProfessionalOut(
        name=None if saved is None else saved.name,
        trade_name=None if saved is None else saved.trade_name,
        tax_id=None if saved is None or saved.tax_id is None else str(saved.tax_id),
        address=None if saved is None else saved.address,
        phone=None if saved is None or saved.phone is None else str(saved.phone),
        email=None if saved is None or saved.email is None else str(saved.email),
        iban=None if saved is None or saved.iban is None else str(saved.iban),
        payment_days=DEFAULT_PAYMENT_DAYS if saved is None else saved.payment_days,
        invoice_series=str(view.next_number.series),
        lock_version=0 if saved is None else saved.lock_version,
        tax_id_locked=view.tax_id_locked,
        series_locked=view.series_locked,
        next_number=str(view.next_number),
        series_clash=(
            None
            if view.clash is None
            else SeriesClashOut(
                example=view.clash.example,
                proposed_series=None if view.clash.proposed is None else str(view.clash.proposed),
            )
        ),
    )
