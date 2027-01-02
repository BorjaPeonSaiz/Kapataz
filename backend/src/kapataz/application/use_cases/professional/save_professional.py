"""Guarda «Mis datos» (RF-CF-01, D2 y D4 de la propuesta 02, ``docs/08`` §4).

Solo el nombre es obligatorio: lo que hace falta para emitir se exige al
emitir (RN-F-06). El NIF no cambia con facturas emitidas, y la serie no cambia
con facturas de este año ni a una que ya usó otro programa.

La cabeza de la cadena se bloquea antes de leer nada, como al emitir: así una
emisión a la vez no puede numerar con la serie o firmar con el NIF que se
están cambiando. Dos guardados a la vez se ordenan igual, y el segundo ve el
``lock_version`` del primero.

Lo que tenía antes se guarda para seguir ocultándolo a Claude (S10-54).
"""

from dataclasses import dataclass, field

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.application.use_cases.professional.common import ProfessionalView, professional_view
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.numbering import Series
from kapataz.domain.clock import Clock
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.errors import DataModifiedError
from kapataz.domain.former_data import replaced_professional_data
from kapataz.domain.settings.iban import Iban
from kapataz.domain.settings.phone_number import PhoneNumber
from kapataz.domain.settings.professional import (
    Professional,
    check_series_change,
    check_tax_id_change,
)
from kapataz.domain.spain_time import spain_date


@dataclass(frozen=True, slots=True, kw_only=True)
class ProfessionalData:
    """Lo que escribe el profesional. Los objetos de valor ya ocultan su contenido en el repr."""

    name: str = field(repr=False)
    trade_name: str | None = field(repr=False)
    tax_id: TaxId | None
    address: str | None = field(repr=False)
    phone: PhoneNumber | None
    email: EmailAddress | None
    iban: Iban | None
    payment_days: int
    invoice_series: Series


class SaveProfessional:
    def __init__(
        self, uow_factory: UnitOfWorkFactory, clock: Clock, subscriptions: SubscriptionPort
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._subscriptions = subscriptions

    async def execute(
        self, tenant_id: TenantId, data: ProfessionalData, *, lock_version: int
    ) -> ProfessionalView:
        await require_active_subscription(self._subscriptions, tenant_id)
        now = self._clock.now()
        year = spain_date(now).year
        changed = Professional(
            tenant_id=tenant_id,
            name=data.name,
            trade_name=data.trade_name,
            tax_id=data.tax_id,
            address=data.address,
            phone=data.phone,
            email=data.email,
            iban=data.iban,
            payment_days=data.payment_days,
            invoice_series=data.invoice_series,
            updated_at=now,
            lock_version=lock_version,
        )
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            await uow.billing_chain.lock_head()
            current = await uow.professional.get()
            if current is not None:
                current.ensure_lock_version(lock_version)
            elif lock_version != 0:
                raise DataModifiedError("Tus datos han cambiado desde que los abriste.")
            current_series = Series.invoices() if current is None else current.invoice_series
            counter = await uow.series_counters.get(current_series, year)
            check_tax_id_change(
                None if current is None else current.tax_id,
                changed.tax_id,
                has_issued=await uow.invoices.has_issued(),
            )
            check_series_change(
                current_series,
                changed.invoice_series,
                in_use=counter.last_number is not None,
                printed_numbers=await uow.billing_queries.printed_invoice_numbers(year),
            )
            saved = await uow.professional.save(changed)
            if current is not None:
                await uow.professional.former.remember(
                    tenant_id, replaced_professional_data(current, saved)
                )
            view = await professional_view(uow, saved, year)
            await uow.commit()
        return view
