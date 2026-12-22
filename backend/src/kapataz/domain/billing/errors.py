"""Errores de facturación.

Los slugs son estables: la API los traduce a ``/problemas/<slug>`` (RFC 9457).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar

from kapataz.domain.billing.ids import InvoiceId, QuoteLineId
from kapataz.domain.errors import DomainError

if TYPE_CHECKING:
    from kapataz.domain.billing.money import Money


class InvalidAmountError(DomainError):
    """Importe, cantidad o porcentaje fuera de lo que admite el dominio."""

    slug = "importe-no-valido"


class InvalidTaxRateError(DomainError):
    slug = "tipo-de-iva-no-valido"


class InvalidSeriesError(DomainError):
    slug = "serie-no-valida"


class SeriesNotAvailableError(DomainError):
    """Serie reservada, ocupada por el histórico de este año o ya fijada (D4)."""

    slug = "serie-no-disponible"


class InvalidDocumentNumberError(DomainError):
    slug = "numero-no-valido"


class InvalidLineItemError(DomainError):
    slug = "linea-no-valida"


class InvalidInvoiceError(DomainError):
    """El borrador incumple una regla de la factura (tipo, fase, garantía…)."""

    slug = "factura-no-valida"


class MixedVatLinesError(DomainError):
    """RN-F-13: una factura lleva un solo tipo de IVA y sus líneas piden dos.

    Pasa al mezclar la obra al 10 % (o con inversión) con algo que solo se
    vende, que va al 21 % en otra factura.
    """

    slug = "lineas-con-otro-iva"


class InvoiceModifiedError(DomainError):
    """Bloqueo optimista: otro cambio del borrador se guardó después de abrirlo."""

    slug = "factura-modificada"


class PhaseNotAvailableError(DomainError):
    """RF-FA-10: esa fase del presupuesto no se puede preparar ahora (``docs/08`` §8.3).

    ``reason`` es un código estable: la pantalla pone el texto.
    """

    slug = "fase-no-disponible"

    QUOTE_NOT_ACCEPTED: ClassVar[str] = "quote_not_accepted"
    QUOTE_INVOICED: ClassVar[str] = "quote_invoiced"
    ALREADY_PREPARED: ClassVar[str] = "already_prepared"
    ALREADY_ISSUED: ClassVar[str] = "already_issued"
    # Por fases (ADR-033).
    NO_WORKS: ClassVar[str] = "no_works"
    NO_PRIOR_PHASES: ClassVar[str] = "no_prior_phases"
    PHASE_NOT_ISSUED: ClassVar[str] = "phase_not_issued"
    # De un borrador de la fase final: al emitirlo o al dar la obra por facturada.
    PRIOR_INVOICES_CHANGED: ClassVar[str] = "prior_invoices_changed"
    OVERBILLED: ClassVar[str] = "overbilled"
    NOTHING_TO_INVOICE: ClassVar[str] = "nothing_to_invoice"
    STILL_TO_INVOICE: ClassVar[str] = "still_to_invoice"

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(f"Esa fase no se puede preparar ahora: {reason}.")


class InvoiceAlreadyIssuedError(DomainError):
    """RN-F-02: una factura emitida no se modifica; se rectifica."""

    slug = "factura-emitida-inmutable"


class IssuedAmountsMismatchError(DomainError):
    """RN-F-02: los importes guardados de una factura emitida no cuadran con sus líneas.

    Solo pasa si alguien cambia la fila fuera de la app o si cambia el cálculo
    de importes (ADR-009). En los dos casos hay que saberlo: mostrar otros
    importes que los emitidos sería cambiar la factura sin decirlo.
    """

    slug = "factura-emitida-descuadrada"


class MissingIssueDataError(DomainError):
    """RN-F-06: falta algún dato obligatorio para emitir.

    ``missing`` lleva códigos estables (``recipient_tax_id``, ``description``…)
    para que la pantalla de confirmación diga qué falta sin interpretar el texto.
    """

    slug = "faltan-datos-obligatorios"

    def __init__(self, missing: Sequence[str]) -> None:
        self.missing = tuple(missing)
        super().__init__("Faltan datos obligatorios para emitir: " + ", ".join(self.missing))


class IssueDateBeforeLastError(DomainError):
    """RN-F-04: la fecha de expedición no puede ser anterior a la última de la serie."""

    slug = "fecha-anterior-a-la-ultima-emitida"


class NegativeInvoiceBaseError(DomainError):
    """RN-F-12: no se emite una factura con base negativa; se rectifica."""

    slug = "base-negativa"


class InvalidQuoteError(DomainError):
    slug = "presupuesto-no-valido"


class InvalidQuoteTransitionError(DomainError):
    """RF-PR-04: el cambio de estado pedido no está permitido desde el actual."""

    slug = "cambio-de-estado-no-permitido"


class QuoteNotEditableError(DomainError):
    """Un presupuesto aceptado, rechazado, caducado o facturado ya no se edita."""

    slug = "presupuesto-no-editable"


@dataclass(frozen=True, slots=True)
class MissingQuoteData:
    """Un dato que falta para enviar un presupuesto: su código y, si es de una línea, cuál.

    Los códigos son estables y la API los pasa tal cual en el 422 (D5 de
    ``docs/07``): la pantalla decide el texto por el código. ``issuer`` no es
    del presupuesto sino de «Mis datos»: sin ellos, el PDF enviado no diría
    nunca de quién es.
    """

    LINES: ClassVar[str] = "lines"
    LINE_PRICE: ClassVar[str] = "line_price"
    RECIPIENT_TYPE: ClassVar[str] = "recipient_type"
    DWELLING: ClassVar[str] = "dwelling_over_two_years"
    ISSUER: ClassVar[str] = "issuer"

    field: str
    line_id: QuoteLineId | None = None

    def __post_init__(self) -> None:
        if self.field not in {
            self.LINES,
            self.LINE_PRICE,
            self.RECIPIENT_TYPE,
            self.DWELLING,
            self.ISSUER,
        }:
            raise ValueError(self.field)
        if (self.field == self.LINE_PRICE) != (self.line_id is not None):
            msg = "Solo el precio que falta es de una línea concreta."
            raise ValueError(msg)


class QuoteNotReadyToSendError(DomainError):
    """Falta algo para enviar el presupuesto (ADR-034, D5 de ``docs/07``).

    ``missing`` dice qué, con un ``MissingQuoteData`` por dato y uno por cada
    línea sin precio. El mensaje solo lleva los códigos, nunca un concepto.
    """

    slug = "faltan-datos-para-enviar"

    def __init__(self, missing: Sequence[MissingQuoteData]) -> None:
        self.missing = tuple(missing)
        fields = dict.fromkeys(item.field for item in self.missing)
        super().__init__("Faltan datos para enviar el presupuesto: " + ", ".join(fields))


class UnsentQuoteVersionError(InvalidQuoteTransitionError):
    """D4 de ``docs/07``: con una versión nueva sin enviar, la enviada no se acepta ni rechaza."""

    slug = "version-nueva-sin-enviar"


class QuoteModifiedError(DomainError):
    """Bloqueo optimista (ADR-034): otro cambio se guardó después de abrir el presupuesto."""

    slug = "presupuesto-modificado"


class QuoteNotFoundError(DomainError):
    """El presupuesto no existe en la cuenta. Uno de otra cuenta tampoco existe: 404, nunca 403."""

    slug = "presupuesto-no-encontrado"


class PaymentExceedsPendingError(DomainError):
    """RN-F-10: un cobro no puede superar lo pendiente de la factura."""

    slug = "cobro-superior-al-pendiente"

    def __init__(self, pending: "Money") -> None:
        self.pending = pending
        super().__init__(f"Quedan {pending} € por cobrar.")


class InvalidPaymentError(DomainError):
    slug = "cobro-no-valido"


class PaymentNotFoundError(DomainError):
    """El cobro no existe en la cuenta o no es de esa factura."""

    slug = "cobro-no-encontrado"


class RefundExceedsOverpaidError(DomainError):
    """ADR-037: no se devuelve más de lo cobrado de más. Lleva cuánto hay que devolver."""

    slug = "devolucion-superior-a-lo-cobrado-de-mas"

    def __init__(self, refundable: "Money") -> None:
        self.refundable = refundable
        super().__init__(f"Hay que devolver {refundable} €.")


class PaymentAlreadyVoidedError(DomainError):
    """Un movimiento se anula una vez y sin vuelta atrás."""

    slug = "movimiento-ya-anulado"


class VoidNotAllowedError(DomainError):
    """Sin ese cobro, lo devuelto sería más que lo cobrado: antes se anula la devolución."""

    slug = "anulacion-no-permitida"


class InvoiceNotIssuedError(DomainError):
    """Un borrador no se cobra, no se reclama y no se rectifica."""

    slug = "factura-sin-emitir"


class InvoiceSubstitutedError(DomainError):
    """La factura ya tiene una sustituta: se cobra y se corrige esa (ADR-037)."""

    slug = "factura-ya-sustituida"

    def __init__(self, substituted_by: InvoiceId) -> None:
        self.substituted_by = substituted_by
        super().__init__("Esta factura ya se sustituyó por otra.")


class InvoiceNotOverdueError(DomainError):
    """RF-FA-14: solo se reclama lo vencido."""

    slug = "factura-no-vencida"


class CorrectionNotAvailableError(DomainError):
    """RF-FA-04: esa rectificativa no se puede preparar (``docs/08`` §10.2).

    ``reason`` es un código estable: la pantalla pone el texto. ``extra_vat``
    solo va con ``vat_increase``: lo que tiene que ingresar el profesional.
    """

    slug = "correccion-no-disponible"

    # Ya hay un borrador que corrige esta factura o una que comparte saldo.
    DRAFT_EXISTS: ClassVar[str] = "draft_exists"
    # Es una rectificativa por diferencias: se corrige la factura original.
    DIFFERENCE_CORRECTIVE: ClassVar[str] = "difference_corrective"
    # Con garantía, solo por diferencias (E5, ADR-037).
    GUARANTEE: ClassVar[str] = "guarantee"
    # Otra rectificativa la corrige a la vez que a otras facturas.
    SHARED_CORRECTION: ClassVar[str] = "shared_correction"
    VAT_INCREASE: ClassVar[str] = "vat_increase"
    NOTHING_TO_CORRECT: ClassVar[str] = "nothing_to_correct"
    # Quitaría más de lo que queda facturado.
    EXCEEDS_INVOICED: ClassVar[str] = "exceeds_invoiced"
    # La fase final de la que sale no está facturada de más.
    NOT_OVERBILLED: ClassVar[str] = "not_overbilled"

    def __init__(self, reason: str, extra_vat: "Money | None" = None) -> None:
        self.reason = reason
        self.extra_vat = extra_vat
        super().__init__(f"Esa corrección no se puede preparar: {reason}.")


class InvalidBillingRecordError(DomainError):
    slug = "registro-de-facturacion-no-valido"


class InvalidPhaseError(DomainError):
    """Datos de una fase de facturación que no cuadran (RN-F-12)."""

    slug = "fase-no-valida"


class InvoiceNotFoundError(DomainError):
    """La factura no existe en la cuenta. Una de otra cuenta tampoco existe: 404, nunca 403."""

    slug = "factura-no-encontrada"
