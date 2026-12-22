"""Cobros y devoluciones de facturas (``Payment``, RF-FA-06, RN-F-10, RN-F-13, ADR-037).

El estado de cobro es independiente del fiscal: sale de los movimientos
registrados, no de la factura, que una vez emitida no cambia (RN-F-02). Cuánto
queda por cobrar o por devolver está en ``balance``.
"""

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.errors import InvalidPaymentError
from kapataz.domain.billing.ids import InvoiceId, PaymentId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.tax import TaxRate, VatTreatment


class PaymentMethod(StrEnum):
    CASH = "cash"
    CARD = "card"
    TRANSFER = "transfer"
    BIZUM = "bizum"
    CHEQUE = "cheque"
    DEPOSIT = "deposit"


_NOT_NAMED_BY_THE_LAW = frozenset({PaymentMethod.CASH, PaymentMethod.BIZUM})


class PaymentKind(StrEnum):
    """Qué es un movimiento: dinero que entra o que se devuelve (ADR-037)."""

    PAYMENT = "payment"
    REFUND = "refund"


@dataclass(frozen=True, slots=True, kw_only=True)
class Payment:
    """Movimiento de una factura: un cobro o una devolución, con fecha y forma de pago.

    El importe es siempre positivo; ``kind`` dice el sentido. No se edita: uno
    mal apuntado se anula (``voided_at``), sigue a la vista y deja de contar.
    """

    id: PaymentId
    tenant_id: TenantId
    invoice_id: InvoiceId
    amount: Money
    paid_at: date
    method: PaymentMethod
    created_at: datetime
    kind: PaymentKind = PaymentKind.PAYMENT
    voided_at: datetime | None = None

    def __post_init__(self) -> None:
        if not self.amount.is_positive():
            raise InvalidPaymentError("Un cobro es un importe mayor que cero.")
        if self.created_at.tzinfo is None or (
            self.voided_at is not None and self.voided_at.tzinfo is None
        ):
            raise InvalidPaymentError("La fecha de registro debe llevar zona horaria.")

    @property
    def is_refund(self) -> bool:
        return self.kind is PaymentKind.REFUND

    @property
    def is_voided(self) -> bool:
        return self.voided_at is not None


def check_paid_at(paid_at: date, today: date) -> None:
    """No se apunta un cobro futuro; sí uno anterior a la factura, como el de un anticipo.

    ``today`` es la fecha en España, del ``Clock`` de quien llama.
    """
    if paid_at > today:
        raise InvalidPaymentError("La fecha del cobro no puede ser futura.")


def warns_payment_on_reduced_works(treatment: VatTreatment, method: PaymentMethod) -> bool:
    """Aviso del RDL 29/2026 (RN-F-13): el 10 % de una obra exige pago bancario.

    Exige tarjeta, transferencia, cheque nominativo o ingreso en cuenta. Se
    avisa del efectivo y de Bizum, que la norma no nombra; la app no bloquea
    el cobro.
    """
    return treatment.rate == TaxRate.reduced() and method in _NOT_NAMED_BY_THE_LAW
