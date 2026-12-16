"""Entidad Professional: datos del emisor, una por cuenta (RF-CF-01, RN-F-06).

Lo mínimo que necesita la emisión es nombre o razón social, NIF y domicilio.
«Mis datos» (``docs/08`` §4) puede guardarlos a medias, por eso
el NIF y el domicilio son opcionales aquí y se exigen al emitir, igual que en
``Customer``. El nombre comercial, el teléfono, el email y el IBAN son datos
de contacto y de cobro que salen en el documento y que la seudonimización
reconoce como del profesional (ADR-030); ninguno es obligatorio para emitir.

El plazo de pago y la serie de las facturas se aplican al emitir. Cambiar el
NIF o la serie tiene reglas que dependen de lo ya emitido y del histórico
(``check_tax_id_change`` y ``check_series_change``): el caso de uso trae los
hechos y las llama. El logotipo llega con el asistente de primer arranque.
"""

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.aeat_limits import MAX_PARTY_NAME_LENGTH
from kapataz.domain.billing.errors import SeriesNotAvailableError
from kapataz.domain.billing.numbering import Series
from kapataz.domain.customers.model import MAX_ADDRESS_LENGTH, is_valid_address
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.errors import DataModifiedError, DomainError
from kapataz.domain.redaction import masked_repr, name_repr
from kapataz.domain.settings.iban import Iban
from kapataz.domain.settings.phone_number import PhoneNumber
from kapataz.domain.text import is_trimmed, is_trimmed_text

# El nombre comercial no va al registro de la AEAT, pero comparte hueco con la
# razón social en el documento: mismo límite.
MAX_TRADE_NAME_LENGTH = MAX_PARTY_NAME_LENGTH
# Plazo de pago en días desde la expedición; 0 es «al contado» (docs/08 §4).
DEFAULT_PAYMENT_DAYS: Final = 30
MAX_PAYMENT_DAYS: Final = 365


class InvalidProfessionalError(DomainError):
    slug = "datos-del-profesional-no-validos"


class TaxIdLockedError(DomainError):
    """El NIF va en las facturas emitidas y en la cadena: con ellas, no cambia."""

    slug = "nif-con-facturas-emitidas"


@dataclass(frozen=True, slots=True, kw_only=True)
class Professional:
    """Emisor de las facturas de una cuenta. Mismas reglas de nombre y domicilio que ``Party``.

    El email, el teléfono y el IBAN llegan ya validados en su objeto de valor.
    """

    tenant_id: TenantId
    name: str
    tax_id: TaxId | None
    address: str | None
    updated_at: datetime
    trade_name: str | None = None
    phone: PhoneNumber | None = None
    email: EmailAddress | None = None
    iban: Iban | None = None
    payment_days: int = DEFAULT_PAYMENT_DAYS
    invoice_series: Series = field(default_factory=Series.invoices)
    # Bloqueo optimista, como ``Quote.lock_version``: 0 si aún no se ha guardado.
    lock_version: int = 0

    def __post_init__(self) -> None:
        if not is_trimmed(self.name):
            raise InvalidProfessionalError("El nombre o razón social no puede estar vacío.")
        if len(self.name) > MAX_PARTY_NAME_LENGTH:
            msg = f"El nombre o razón social admite {MAX_PARTY_NAME_LENGTH} caracteres."
            raise InvalidProfessionalError(msg)
        if self.trade_name is not None and not is_trimmed_text(
            self.trade_name, MAX_TRADE_NAME_LENGTH
        ):
            msg = (
                "El nombre comercial no puede estar vacío y admite "
                f"{MAX_TRADE_NAME_LENGTH} caracteres."
            )
            raise InvalidProfessionalError(msg)
        if self.address is not None and not is_valid_address(self.address):
            msg = f"El domicilio no puede estar vacío y admite {MAX_ADDRESS_LENGTH} caracteres."
            raise InvalidProfessionalError(msg)
        if self.updated_at.tzinfo is None:
            raise InvalidProfessionalError("La fecha de cambio debe llevar zona horaria.")
        if not 0 <= self.payment_days <= MAX_PAYMENT_DAYS:
            msg = f"El plazo de pago va de 0 a {MAX_PAYMENT_DAYS} días."
            raise InvalidProfessionalError(msg)
        if self.invoice_series.is_reserved:
            msg = "Las series R y P están reservadas para rectificativas y presupuestos."
            raise SeriesNotAvailableError(msg)

    def ensure_lock_version(self, expected: int) -> None:
        """Rechaza un cambio hecho sobre una copia antigua (bloqueo optimista)."""
        if expected != self.lock_version:
            raise DataModifiedError("Tus datos han cambiado desde que los abriste.")

    def __repr__(self) -> str:
        # Política común de ``domain.redaction``. El nombre comercial también:
        # el de un autónomo suele llevar su nombre o su apellido. El NIF, el
        # teléfono, el email y el IBAN se ocultan en su objeto de valor.
        return masked_repr(self, name=name_repr, trade_name=name_repr, address=name_repr)


def check_tax_id_change(current: TaxId | None, new: TaxId | None, *, has_issued: bool) -> None:
    """Con facturas emitidas, el NIF del emisor ya no cambia (``docs/08`` §4)."""
    if has_issued and new != current:
        raise TaxIdLockedError("El NIF no se puede cambiar: ya hay facturas emitidas con él.")


def series_is_locked(series: Series, *, in_use: bool, printed_numbers: Collection[str]) -> bool:
    """Si la serie está fijada hasta el 1 de enero: en uso y sin choque con el histórico."""
    return in_use and not any(series.clashes_with(number) for number in printed_numbers)


def check_series_change(
    current: Series, new: Series, *, in_use: bool, printed_numbers: Collection[str]
) -> None:
    """Reglas para cambiar la serie de las facturas (D4).

    ``in_use`` dice si la serie actual ya ha numerado una factura este año, y
    ``printed_numbers`` son los números del histórico de este año. Guardar sin
    cambiarla siempre vale: si choca, la pantalla avisa y no se emite con ella
    (``docs/08`` §4). Por eso una serie en uso que choca sí se puede cambiar:
    si no, al importar facturas de esa serie no se podría emitir hasta enero.
    """
    if new == current:
        return
    if series_is_locked(current, in_use=in_use, printed_numbers=printed_numbers):
        msg = f"La serie {current} ya tiene facturas este año: no cambia hasta el 1 de enero."
        raise SeriesNotAvailableError(msg)
    if any(new.clashes_with(number) for number in printed_numbers):
        msg = f"La serie {new} ya se usó este año en las facturas importadas."
        raise SeriesNotAvailableError(msg)
