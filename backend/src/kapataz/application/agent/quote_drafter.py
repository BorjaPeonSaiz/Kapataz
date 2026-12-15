"""Preparador de ``proponer_presupuesto`` (RF-PR-02, RF-PR-03, D5).

Pasa lo que pide el modelo a ``propose_quote``, que pone los precios y los
importes, y cuenta el resultado al modelo: los importes, como ``Money`` (van
en marcadores, RN-02), y que la propuesta solo está pendiente de confirmar.

Un seudónimo que queda sin restituir (``[PERSONA_9]``, o un NIF en el nombre)
no se puede guardar en un presupuesto: la llamada vuelve al modelo con error.
"""

from collections.abc import Iterable, Mapping
from typing import Final

from kapataz.application.agent.executors import ToolContext
from kapataz.application.agent.proposals import ProposalDraft
from kapataz.application.agent.references import EntityInfo, EntityRef, RefKind
from kapataz.application.agent.results import (
    ToolExecutionError,
    ToolOutput,
    ToolValue,
    UntrustedText,
)
from kapataz.application.agent.tool_messages import CUSTOMER_NOT_FOUND
from kapataz.application.agent.tool_specs import ProposeQuoteArgs, ToolArguments
from kapataz.application.errors import ApplicationError
from kapataz.application.ports.billing_queries import BillingQueryTimeoutError
from kapataz.application.ports.persistence import UnitOfWork
from kapataz.application.ports.pseudonymizer import ALIAS_PATTERN
from kapataz.application.use_cases.documents.common import CustomerNotFoundError
from kapataz.application.use_cases.prices.propose_quote_lines import SimilarQuoteNotFoundError
from kapataz.application.use_cases.quotes.quote_proposal import (
    ProposedLine,
    QuoteProposal,
    RequestedLine,
    RequestedQuote,
    SimilarCustomerExistsError,
    propose_quote,
)
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.billing.quote import PriceReferenceKind, PriceSourceKind
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.errors import DomainError

PENDING: Final = (
    "Propuesta preparada, sin guardar: el autónomo la ve en una tarjeta y decide si la confirma."
)
UNRESOLVED_ALIAS: Final = (
    "Hay una etiqueta entre corchetes que no se puede usar en un presupuesto: "
    "escribe solo nombres o lugares que haya dicho el autónomo, o quítala."
)
SIMILAR_CUSTOMER: Final = (
    "Ya hay algún cliente con un nombre parecido: búscalo con buscar_clientes y pregunta al "
    "autónomo si es ese. Si es otro, tiene que crear el cliente desde la aplicación."
)
NOT_A_QUOTE: Final = "Ese documento no es un presupuesto que se pueda repetir."
INVALID_QUOTE: Final = "Esos datos no valen para un presupuesto: revisa las líneas y el cliente."

_QUOTE_KINDS: Final = {
    RefKind.QUOTE: PriceReferenceKind.QUOTE,
    RefKind.DOCUMENT: PriceReferenceKind.HISTORICAL_QUOTE,
}
_ORIGINS: Final = {
    PriceSourceKind.CATALOG: "catalogo",
    PriceSourceKind.HISTORY_MEDIAN: "mediana_del_historico",
    PriceSourceKind.SIMILAR_QUOTE: "presupuesto_parecido",
    PriceSourceKind.MANUAL: "a_mano",
    PriceSourceKind.NONE: "sin_precio",
}


class QuoteProposalDrafter:
    """``ProposalDrafter`` de ``proponer_presupuesto``."""

    async def draft(
        self, uow: UnitOfWork, context: ToolContext, arguments: ToolArguments
    ) -> ProposalDraft:
        if not isinstance(arguments, ProposeQuoteArgs):
            msg = "Parámetros de otra herramienta."
            raise TypeError(msg)
        if any(ALIAS_PATTERN.search(text) for text in _texts(arguments)):
            raise ToolExecutionError(UNRESOLVED_ALIAS)
        try:
            proposal = await propose_quote(
                uow, _requested(context, arguments), today=context.today, at=context.now
            )
        except CustomerNotFoundError:
            raise ToolExecutionError(CUSTOMER_NOT_FOUND) from None
        except SimilarCustomerExistsError:
            raise ToolExecutionError(SIMILAR_CUSTOMER) from None
        except SimilarQuoteNotFoundError:
            raise ToolExecutionError(NOT_A_QUOTE) from None
        except BillingQueryTimeoutError:
            # No es un dato mal puesto: el modelo no tiene que corregir las líneas.
            raise
        except (ApplicationError, DomainError, ValueError):
            # Un texto o una cantidad que el dominio no admite. Sin el valor.
            raise ToolExecutionError(INVALID_QUOTE) from None
        base = proposal.totals(at=context.now).base
        return ProposalDraft(proposal.to_payload(), _output(proposal, base))


def _texts(arguments: ProposeQuoteArgs) -> Iterable[str]:
    yield arguments.cliente_nuevo or ""
    yield arguments.asunto or ""
    for line in arguments.lineas:
        yield line.concepto
        yield line.unidad or ""


def _requested(context: ToolContext, arguments: ProposeQuoteArgs) -> RequestedQuote:
    customer = context.resolved.get("cliente_id")
    cited = arguments.presupuesto_parecido
    return RequestedQuote(
        customer=arguments.cliente_nuevo or "" if customer is None else CustomerId(customer),
        subject=arguments.asunto,
        lines=tuple(
            RequestedLine(
                description=line.concepto,
                quantity=Quantity.of(line.cantidad.replace(",", ".")),
                unit=line.unidad,
            )
            for line in arguments.lineas
        ),
        # La referencia ya está resuelta; su prefijo dice de qué clase es.
        similar_quote=None
        if cited is None
        else (_QUOTE_KINDS[RefKind(cited[0])], context.resolved["presupuesto_parecido"]),
    )


def _output(proposal: QuoteProposal, base: Money) -> ToolOutput:
    customer: dict[str, ToolValue] = {
        "cliente": UntrustedText(proposal.customer_name)
        if proposal.customer_id is None
        else EntityRef(
            RefKind.CUSTOMER,
            proposal.customer_id,
            EntityInfo(customer_name=proposal.customer_name),
        ),
        "cliente_nuevo": proposal.is_new_customer,
    }
    unpriced = sum(1 for item in proposal.lines if not item.line.is_priced)
    return ToolOutput(
        {
            "resultado": PENDING,
            **customer,
            "lineas": [_line(item) for item in proposal.lines],
            "base_imponible": base,
            "lineas_sin_precio": unpriced,
        },
        row_count=len(proposal.lines),
    )


def _line(item: ProposedLine) -> Mapping[str, ToolValue]:
    line = item.line
    return {
        "concepto": UntrustedText(line.description),
        "cantidad": line.quantity.value,
        "precio_unitario": line.unit_price,
        "importe": line.priced_base,
        "origen_del_precio": _ORIGINS[line.price_source.kind],
        "muestras": item.sample_count,
    }
