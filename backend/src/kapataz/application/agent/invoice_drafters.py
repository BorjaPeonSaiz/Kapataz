"""Preparadores de ``proponer_factura``, ``proponer_rectificativa`` y ``proponer_cobro`` (D5).

Pasan lo que pide el modelo a la propuesta de cada una (``invoice_proposal``,
``correction_proposal`` y ``payment_proposal``), que no escribe nada, y le
cuentan el resultado: que solo está pendiente de confirmar y que confirmar no
emite (ADR-018, S6-15).

**Importes** (ADR-018, «Precisiones del Bloque 8»). El modelo no da precios
de una factura. Un anticipo, un cobro o un precio corregido sí los da el
usuario: el preparador solo los acepta si esa cifra está en un mensaje suyo
de la conversación (``ToolContext.user_amounts``); si no, la llamada vuelve
al modelo con error y tiene que preguntarlo.

Un seudónimo que queda sin restituir no se puede guardar en una factura: la
llamada vuelve al modelo con error, como en ``proponer_presupuesto``.
"""

from decimal import Decimal
from typing import Final

from kapataz.application.agent.executors import ToolContext
from kapataz.application.agent.proposal_texts import reject_aliases, reject_amounts
from kapataz.application.agent.proposals import ProposalDraft
from kapataz.application.agent.references import EntityInfo, EntityRef, RefKind
from kapataz.application.agent.results import ToolExecutionError, ToolOutput
from kapataz.application.agent.tool_messages import CUSTOMER_NOT_FOUND
from kapataz.application.agent.tool_specs import (
    CorrectionLineArgs,
    ProposeCorrectionArgs,
    ProposeInvoiceArgs,
    ProposePaymentArgs,
    ToolArguments,
)
from kapataz.application.errors import ApplicationError
from kapataz.application.ports.persistence import UnitOfWork
from kapataz.application.use_cases.documents.common import CustomerNotFoundError
from kapataz.application.use_cases.invoices.correction_proposal import (
    CorrectionDataError,
    RequestedCorrection,
    RequestedLineChange,
    propose_correction,
)
from kapataz.application.use_cases.invoices.invoice_proposal import (
    QuoteLineNotMatchedError,
    RequestedInvoice,
    RequestedInvoiceLine,
    UnpricedLineError,
    propose_invoice,
)
from kapataz.application.use_cases.invoices.payment_proposal import (
    RequestedPayment,
    propose_payment,
)
from kapataz.domain.billing.codes import BillingPhase
from kapataz.domain.billing.correction import CorrectionCause
from kapataz.domain.billing.errors import (
    CorrectionNotAvailableError,
    InvalidPaymentError,
    InvoiceNotFoundError,
    InvoiceNotIssuedError,
    InvoiceSubstitutedError,
    PaymentExceedsPendingError,
    PhaseNotAvailableError,
    QuoteNotFoundError,
)
from kapataz.domain.billing.ids import InvoiceId, QuoteId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.payment import PaymentMethod
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.errors import DomainError

PENDING_DRAFT: Final = (
    "Propuesta preparada, sin guardar: el autónomo la ve en una tarjeta y decide si la "
    "confirma. Al confirmarla se crea solo el borrador: no se emite. Para emitirla, tiene que "
    "revisarla y pulsar «Emitir» en la pantalla de la factura."
)
PENDING_PAYMENT: Final = (
    "Propuesta preparada, sin guardar: el autónomo la ve en una tarjeta y decide si la "
    "confirma. Al confirmarla, el cobro queda apuntado."
)
AMOUNT_NOT_SAID: Final = (
    "Ese importe no lo ha escrito el autónomo en la conversación: pregúntaselo. No lo calcules "
    "ni lo saques de otra herramienta."
)
QUOTE_NOT_FOUND: Final = "Ese presupuesto ya no existe en la cuenta."
UNPRICED_LINE: Final = (
    "Algún trabajo no tiene precio en el catálogo ni en lo facturado, y una factura no lleva "
    "líneas sin precio. Dile al autónomo que la prepare desde la pantalla de facturas."
)
LINE_NOT_MATCHED: Final = (
    "No sé con seguridad a qué línea te refieres con algún concepto. Pregunta al autónomo cómo "
    "se llama esa línea en el documento, o que lo haga desde la pantalla."
)
INVALID_INVOICE: Final = "Esos datos no valen para una factura: revisa las líneas y la fase."
_PHASE_MESSAGES: Final = {
    PhaseNotAvailableError.QUOTE_NOT_ACCEPTED: (
        "El presupuesto no está aceptado: no se puede facturar todavía."
    ),
    PhaseNotAvailableError.QUOTE_INVOICED: "Esa obra ya está facturada.",
    PhaseNotAvailableError.ALREADY_PREPARED: (
        "Ya hay un borrador de esa fase: dile al autónomo que lo revise en la pantalla de facturas."
    ),
}
PHASE_NOT_AVAILABLE: Final = (
    "Esa fase no se puede preparar ahora. Dile al autónomo que lo mire en la pantalla "
    "«Facturar» del presupuesto."
)
INVOICE_NOT_ISSUED: Final = "Esa factura no está emitida: un borrador no se corrige ni se cobra."
INVOICE_SUBSTITUTED: Final = (
    "Esa factura está sustituida por una rectificativa: hay que usar la que la sustituye."
)
_CORRECTION_MESSAGES: Final = {
    CorrectionNotAvailableError.DRAFT_EXISTS: (
        "Esa factura ya tiene un borrador de rectificativa: dile al autónomo que lo revise o lo "
        "borre en la pantalla de la factura."
    ),
    CorrectionNotAvailableError.GUARANTEE: (
        "Con garantía, esa factura solo se corrige por diferencias: con ese motivo, que lo haga "
        "desde «Corregir la factura»."
    ),
    CorrectionNotAvailableError.NOTHING_TO_CORRECT: "Con esos datos no cambia nada de la factura.",
}
CORRECTION_NOT_AVAILABLE: Final = (
    "Esa corrección no se puede preparar así. Dile al autónomo que lo haga desde «Corregir la "
    "factura», en la pantalla de la factura."
)
CORRECTION_DATA: Final = (
    "Faltan o sobran datos para ese motivo: con cantidad_o_precio y trabajo_cambiado van las "
    "líneas que cambian (o importe_cobrado, si la factura es un anticipo); con los demás, nada."
)
PAYMENT_EXCEEDS: Final = "Ese cobro supera lo que queda por cobrar de la factura."
NOTHING_TO_COLLECT: Final = "Esa factura no tiene nada pendiente de cobro."
FUTURE_PAYMENT: Final = "La fecha del cobro no puede ser futura."

_PHASES: Final = {
    "completa": BillingPhase.FULL,
    "anticipo": BillingPhase.ADVANCE,
    "certificacion": BillingPhase.PROGRESS,
    "final": BillingPhase.FINAL,
}
_CAUSES: Final = {
    "no_correspondia": CorrectionCause.NOT_DUE,
    "datos": CorrectionCause.WRONG_DATA,
    "cantidad_o_precio": CorrectionCause.WRONG_AMOUNT,
    "trabajo_cambiado": CorrectionCause.WORK_CHANGED,
}
_METHODS: Final = {
    "transferencia": PaymentMethod.TRANSFER,
    "tarjeta": PaymentMethod.CARD,
    "efectivo": PaymentMethod.CASH,
    "bizum": PaymentMethod.BIZUM,
    "cheque": PaymentMethod.CHEQUE,
    "ingreso_en_cuenta": PaymentMethod.DEPOSIT,
}


def said_amount(context: ToolContext, text: str) -> Money:
    """El importe ``text`` del modelo, si el usuario lo ha escrito en la conversación."""
    value = Decimal(text.replace(",", "."))
    if value not in context.user_amounts:
        raise ToolExecutionError(AMOUNT_NOT_SAID)
    return Money(value)


def _quantity(text: str) -> Quantity:
    return Quantity.of(text.replace(",", "."))


class InvoiceProposalDrafter:
    """``ProposalDrafter`` de ``proponer_factura``."""

    async def draft(
        self, uow: UnitOfWork, context: ToolContext, arguments: ToolArguments
    ) -> ProposalDraft:
        if not isinstance(arguments, ProposeInvoiceArgs):
            msg = "Parámetros de otra herramienta."
            raise TypeError(msg)
        line_texts = [text for line in arguments.lineas for text in (line.concepto, line.unidad)]
        reject_aliases([arguments.descripcion, *line_texts])
        # De un presupuesto, el concepto solo busca su línea: el texto es el del presupuesto.
        written = line_texts if arguments.presupuesto_id is None else []
        reject_amounts(context, [arguments.descripcion, *written])
        gross = (
            None
            if arguments.importe_anticipo is None
            else said_amount(context, arguments.importe_anticipo)
        )
        try:
            requested = _requested_invoice(context, arguments, gross)
            proposal = await propose_invoice(uow, requested, today=context.today, now=context.now)
        except CustomerNotFoundError:
            raise ToolExecutionError(CUSTOMER_NOT_FOUND) from None
        except QuoteNotFoundError:
            raise ToolExecutionError(QUOTE_NOT_FOUND) from None
        except PhaseNotAvailableError as error:
            raise ToolExecutionError(
                _PHASE_MESSAGES.get(error.reason, PHASE_NOT_AVAILABLE)
            ) from None
        except UnpricedLineError:
            raise ToolExecutionError(UNPRICED_LINE) from None
        except QuoteLineNotMatchedError:
            raise ToolExecutionError(LINE_NOT_MATCHED) from None
        except (ApplicationError, DomainError, ValueError):
            # Un texto o una cantidad que el dominio no admite. Sin el valor.
            raise ToolExecutionError(INVALID_INVOICE) from None
        payload = proposal.to_payload()
        total = sum(
            (Money.of(str(d["total"])) for d in proposal.drafts if isinstance(d, dict)),
            Money.zero(),
        )
        return ProposalDraft(
            payload,
            ToolOutput(
                {
                    "resultado": PENDING_DRAFT,
                    "cliente": EntityRef(
                        RefKind.CUSTOMER,
                        proposal.customer_id,
                        EntityInfo(customer_name=proposal.customer_name),
                    ),
                    "borradores": len(proposal.drafts),
                    "total_con_iva": total,
                    "supera_lo_presupuestado": bool(proposal.warnings),
                },
                row_count=len(proposal.drafts),
            ),
        )


def _requested_invoice(
    context: ToolContext, arguments: ProposeInvoiceArgs, gross: Money | None
) -> RequestedInvoice:
    customer = context.resolved.get("cliente_id")
    quote = context.resolved.get("presupuesto_id")
    return RequestedInvoice(
        customer_id=None if customer is None else CustomerId(customer),
        description=arguments.descripcion,
        quote_id=None if quote is None else QuoteId(quote),
        phase=None if arguments.fase is None else _PHASES[arguments.fase],
        gross_amount=gross,
        lines=tuple(
            RequestedInvoiceLine(
                description=line.concepto, quantity=_quantity(line.cantidad), unit=line.unidad
            )
            for line in arguments.lineas
        ),
    )


class CorrectionProposalDrafter:
    """``ProposalDrafter`` de ``proponer_rectificativa``."""

    async def draft(
        self, uow: UnitOfWork, context: ToolContext, arguments: ToolArguments
    ) -> ProposalDraft:
        if not isinstance(arguments, ProposeCorrectionArgs):
            msg = "Parámetros de otra herramienta."
            raise TypeError(msg)
        # El concepto solo busca la línea de la factura; no se copia.
        reject_aliases(line.concepto for line in arguments.lineas)
        try:
            requested = RequestedCorrection(
                invoice_id=InvoiceId(context.resolved["factura_id"]),
                cause=_CAUSES[arguments.motivo],
                lines=tuple(_line_change(context, line) for line in arguments.lineas),
                gross_amount=None
                if arguments.importe_cobrado is None
                else said_amount(context, arguments.importe_cobrado),
            )
            proposal = await propose_correction(
                uow, requested, today=context.today, now=context.now
            )
        except ToolExecutionError:
            raise
        except (InvoiceNotFoundError, InvoiceNotIssuedError):
            raise ToolExecutionError(INVOICE_NOT_ISSUED) from None
        except InvoiceSubstitutedError:
            raise ToolExecutionError(INVOICE_SUBSTITUTED) from None
        except CorrectionNotAvailableError as error:
            message = _CORRECTION_MESSAGES.get(error.reason, CORRECTION_NOT_AVAILABLE)
            raise ToolExecutionError(message) from None
        except CorrectionDataError:
            raise ToolExecutionError(CORRECTION_DATA) from None
        except QuoteLineNotMatchedError:
            raise ToolExecutionError(LINE_NOT_MATCHED) from None
        except (ApplicationError, DomainError, ValueError):
            raise ToolExecutionError(CORRECTION_NOT_AVAILABLE) from None
        draft = proposal.payload["draft"]
        total = Money.of(str(draft["total"])) if isinstance(draft, dict) else Money.zero()
        return ProposalDraft(
            proposal.payload,
            ToolOutput(
                {"resultado": PENDING_DRAFT, "total_de_la_rectificativa": total}, row_count=1
            ),
        )


def _line_change(context: ToolContext, line: CorrectionLineArgs) -> RequestedLineChange:
    quantity = None if line.cantidad is None else Decimal(line.cantidad.replace(",", "."))
    return RequestedLineChange(
        description=line.concepto,
        quantity=None if quantity is None or quantity.is_zero() else Quantity(quantity),
        unit_price=None if line.precio is None else said_amount(context, line.precio),
        not_done=quantity is not None and quantity.is_zero(),
    )


class PaymentProposalDrafter:
    """``ProposalDrafter`` de ``proponer_cobro``."""

    async def draft(
        self, uow: UnitOfWork, context: ToolContext, arguments: ToolArguments
    ) -> ProposalDraft:
        if not isinstance(arguments, ProposePaymentArgs):
            msg = "Parámetros de otra herramienta."
            raise TypeError(msg)
        amount = None if arguments.importe is None else said_amount(context, arguments.importe)
        requested = RequestedPayment(
            invoice_id=InvoiceId(context.resolved["factura_id"]),
            amount=amount,
            paid_at=arguments.fecha or context.today,
            method=_METHODS[arguments.forma],
        )
        try:
            proposal = await propose_payment(uow, requested, today=context.today)
        except (InvoiceNotFoundError, InvoiceNotIssuedError):
            raise ToolExecutionError(INVOICE_NOT_ISSUED) from None
        except InvoiceSubstitutedError:
            raise ToolExecutionError(INVOICE_SUBSTITUTED) from None
        except PaymentExceedsPendingError:
            message = PAYMENT_EXCEEDS if amount is not None else NOTHING_TO_COLLECT
            raise ToolExecutionError(message) from None
        except InvalidPaymentError:
            raise ToolExecutionError(FUTURE_PAYMENT) from None
        payload = proposal.payload
        return ProposalDraft(
            payload,
            ToolOutput(
                {
                    "resultado": PENDING_PAYMENT,
                    "importe": Money.of(str(payload["amount"])),
                    "quedara_pendiente": Money.of(str(payload["pending_after"])),
                },
                row_count=1,
            ),
        )
