"""Conversión de las propuestas del agente a los esquemas de la API.

Solo traduce formas: lee el contenido firmado (``read_proposal``) y los
importes salen del dominio (``quote_totals``).
"""

from datetime import datetime

from kapataz.api.schemas.documents import decimal_text
from kapataz.api.schemas.pending_actions import (
    PendingActionOut,
    PendingActionResultOut,
    ProposedCustomerOut,
    ProposedQuoteLineOut,
    ProposedQuoteOut,
)
from kapataz.api.schemas.quote_mapping import source_out, totals_out
from kapataz.application.use_cases.quotes.quote_proposal import (
    ProposedLine,
    QuoteProposal,
    read_proposal,
)
from kapataz.domain.assistant.pending_action import PendingAction
from kapataz.domain.assistant.tools import ToolName
from kapataz.domain.billing.quote import PriceSourceKind


def pending_action_out(
    action: PendingAction, *, result_number: str | None = None
) -> PendingActionOut:
    proposal = None
    if action.tool is ToolName.PROPOSE_QUOTE:
        proposal = read_proposal(action.arguments)
    result = action.result
    return PendingActionOut.model_validate(
        {
            "id": action.id,
            "conversation_id": action.conversation_id,
            "tool": action.tool.value,
            "status": action.status.value,
            "created_at": action.created_at,
            "expires_at": action.expires_at,
            "resolved_at": action.resolved_at,
            "executed_at": action.executed_at,
            "quote": None if proposal is None else _quote_out(proposal, action.created_at),
            "result": None
            if result is None
            else PendingActionResultOut(kind=result.kind.value, id=result.id, number=result_number),
        }
    )


def _quote_out(proposal: QuoteProposal, at: datetime) -> ProposedQuoteOut:
    return ProposedQuoteOut(
        title=proposal.title,
        summary=proposal.summary,
        customer=ProposedCustomerOut(
            id=proposal.customer_id,
            name=proposal.customer_name,
            is_new=proposal.is_new_customer,
        ),
        subject=proposal.subject,
        lines=[_line_out(item, position) for position, item in enumerate(proposal.lines, start=1)],
        totals=totals_out(proposal.version(at=at), proposal.totals(at=at)),
    )


def _line_out(item: ProposedLine, position: int) -> ProposedQuoteLineOut:
    line = item.line
    source = source_out(line.price_source, {})
    source.reference_number = item.reference_number
    if line.price_source.kind is PriceSourceKind.NONE:
        source.sample_count = item.sample_count
    return ProposedQuoteLineOut(
        position=position,
        description=line.description,
        quantity=decimal_text(line.quantity.value),
        unit=line.unit,
        unit_price=None if line.unit_price is None else str(line.unit_price.amount),
        amount=None if line.priced_base is None else str(line.priced_base.amount),
        is_material=line.is_material,
        price_source=source,
    )
