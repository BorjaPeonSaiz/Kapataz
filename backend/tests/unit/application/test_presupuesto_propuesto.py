"""Propuesta de presupuesto del agente y su ejecutor (D5, P1, P5, S6-15, ADR-018).

Con el doble en memoria. Lo que se firma es lo que enseña la tarjeta, y al
confirmar se vuelve a calcular: si algo ha cambiado, no se guarda nada.
"""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.application.agent.action_executors import PendingActionExecutors
from kapataz.application.use_cases.documents.common import CustomerNotFoundError
from kapataz.application.use_cases.pending_actions.common import StaleProposalError
from kapataz.application.use_cases.pending_actions.confirm_pending_action import (
    ConfirmPendingAction,
)
from kapataz.application.use_cases.pending_actions.create_quote_from_proposal import (
    CreateQuoteFromProposal,
)
from kapataz.application.use_cases.pending_actions.get_pending_action import GetPendingAction
from kapataz.application.use_cases.quotes.quote_proposal import (
    ProposedLine,
    QuoteProposal,
    RequestedQuote,
    SimilarCustomerExistsError,
    read_proposal,
)
from kapataz.domain.accounts.model import AuthenticatedUser, SessionId, TenantId, UserId
from kapataz.domain.assistant.errors import PendingActionExpiredError
from kapataz.domain.assistant.pending_action import (
    ExecutionResultKind,
    JsonValue,
    PendingActionStatus,
)
from kapataz.domain.assistant.tools import ToolName
from kapataz.domain.audit.model import AuditActor, AuditEventType
from kapataz.domain.billing.ids import QuoteId, QuoteLineId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.billing.quote import (
    PriceReferenceKind,
    PriceSource,
    PriceSourceKind,
    QuoteLine,
    QuoteStatus,
)
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.pending_action_support import SIGNER, store, stored
from tests.proposal_support import (
    CUSTOMER_NAME,
    LIGHT_POINT,
    TWELVE_PRICES,
    proposed,
    quote_action,
    requested_line,
    with_price_history,
)
from tests.quote_support import add_named_customer, add_quote, draft_version, quote_line

if TYPE_CHECKING:
    from kapataz.domain.customers.model import CustomerId

pytestmark = [pytest.mark.req("RN-04"), pytest.mark.req("RF-PR-02")]

NOW = datetime(2026, 12, 15, 9, tzinfo=UTC)
TODAY = NOW.date()
USER = AuthenticatedUser(
    user_id=UserId(UUID(int=2)),
    tenant_id=TenantId(UUID(int=1)),
    email="ana@example.com",
    session_id=SessionId(UUID(int=3)),
)
TENANT = USER.tenant_id


class Setup:
    def __init__(self, *prices: str, customer: str | None = CUSTOMER_NAME) -> None:
        self.factory = with_price_history(MemoryUnitOfWorkFactory(), *prices, today=TODAY)
        self.clock = FrozenClock(NOW)
        self.customer_id: CustomerId | None = None
        if customer is not None:
            self.customer_id = asyncio.run(add_named_customer(self.factory, TENANT, customer))
        self.confirm = ConfirmPendingAction(
            self.factory,
            self.clock,
            SIGNER,
            PendingActionExecutors({ToolName.PROPOSE_QUOTE: CreateQuoteFromProposal(self.clock)}),
            FakeSubscriptions(),
        )

    def propose(self, **changes) -> QuoteProposal:
        values = {"customer": self.customer_id, "lines": (requested_line(),), **changes}
        return asyncio.run(
            proposed(self.factory, TENANT, RequestedQuote(**values), clock=self.clock)
        )

    def pending(self, proposal: QuoteProposal):
        action = quote_action(TENANT, USER.user_id, proposal, clock=self.clock)
        return asyncio.run(store(self.factory, action))

    def execute(self, action):
        return asyncio.run(self.confirm.execute(USER, action.id))

    @property
    def quotes(self):
        return list(self.factory.state.quotes.values())

    @property
    def customers(self):
        return list(self.factory.state.customers.values())

    def assert_nothing_saved(self, action, *, customers: int) -> None:
        assert self.quotes == []
        assert len(self.customers) == customers
        assert self.factory.state.audit_events == {}
        current = asyncio.run(stored(self.factory, action))
        assert current.status is PendingActionStatus.PENDING


# ---------------------------------------------------------------- propuesta


@pytest.mark.req("RF-PR-03")
def test_la_propuesta_lleva_la_mediana_y_no_escribe_nada():
    setup = Setup(*TWELVE_PRICES)

    proposal = setup.propose(subject="Luz del salón")

    [item] = proposal.lines
    assert item.line.unit_price == Money.of("45.00")
    assert item.line.price_source.kind is PriceSourceKind.HISTORY_MEDIAN
    assert item.line.price_source.sample_count == item.sample_count == 12
    assert proposal.totals(at=NOW).base == Money.of("135.00")
    assert proposal.title == "Crear presupuesto para Ana Gil"
    assert proposal.summary == "1 línea. Base: 135,00 €, sin IVA."
    assert (proposal.customer_id, proposal.is_new_customer) == (setup.customer_id, False)
    assert setup.quotes == []


@pytest.mark.req("RN-07")
def test_con_pocas_muestras_la_linea_va_sin_precio_y_dice_cuantas_hay():
    setup = Setup("45.00", "46.00")

    proposal = setup.propose(lines=(requested_line(), requested_line(quantity="2")))

    assert [item.line.unit_price for item in proposal.lines] == [None, None]
    assert [item.sample_count for item in proposal.lines] == [2, 2]
    assert proposal.summary == "2 líneas, sin precio todavía."


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_un_cliente_de_otra_cuenta_no_existe():
    setup = Setup(*TWELVE_PRICES)
    foreign = asyncio.run(add_named_customer(setup.factory, TenantId(uuid4()), "Luis Mora"))

    with pytest.raises(CustomerNotFoundError):
        setup.propose(customer=foreign)


def test_un_cliente_nuevo_solo_se_propone_si_no_hay_ninguno_parecido():
    setup = Setup(*TWELVE_PRICES)

    proposal = setup.propose(customer="Bernardo Quintana")

    assert (proposal.customer_id, proposal.customer_name) == (None, "Bernardo Quintana")
    with pytest.raises(SimilarCustomerExistsError):
        setup.propose(customer="Ana  GIL")


def test_el_presupuesto_parecido_pone_su_precio_en_el_concepto_que_se_llama_igual():
    setup = Setup(*TWELVE_PRICES)
    assert setup.customer_id is not None
    cited = asyncio.run(
        add_quote(
            setup.factory,
            TENANT,
            setup.customer_id,
            version=draft_version(
                1,
                quote_line("30.00", description="Enchufe", unit="ud"),
                quote_line("52.00", description="Punto de luz", unit="ud"),
            ),
        )
    )

    proposal = setup.propose(
        similar_quote=(PriceReferenceKind.QUOTE, cited.id),
        lines=(requested_line("punto de luz"), requested_line("Cuadro eléctrico")),
    )

    first, second = proposal.lines
    assert first.line.unit_price == Money.of("52.00")
    assert first.line.price_source.kind is PriceSourceKind.SIMILAR_QUOTE
    assert first.reference_number == str(cited.number)
    assert first.similar_quote is not None
    assert first.similar_quote.position == 2
    # Lo que no está en ese presupuesto sigue la regla de siempre.
    assert second.similar_quote is None
    assert second.line.price_source.kind is PriceSourceKind.HISTORY_MEDIAN


# ---------------------------------------------------------------- carga firmada

_TEXTS = st.text(
    alphabet=st.characters(categories=("L", "Nd"), include_characters=" <>&'\"./"),
    min_size=1,
    max_size=40,
).filter(lambda text: text == " ".join(text.split()) and text != "")
_CENTS = st.integers(min_value=0, max_value=999_999).map(
    lambda cents: Money.of(f"{cents // 100}.{cents % 100:02d}")
)


@st.composite
def _items(draw) -> ProposedLine:
    price = draw(st.none() | _CENTS)
    source = PriceSource.none() if price is None else PriceSource.manual()
    return ProposedLine(
        line=QuoteLine(
            id=QuoteLineId(UUID(int=0)),
            description=draw(_TEXTS),
            quantity=Quantity(Decimal(draw(st.integers(1, 999_999))) / 1000),
            unit=draw(st.none() | st.just("m²")),
            unit_price=price,
            price_source=source,
        ),
        sample_count=draw(st.integers(0, 300)),
    )


@given(name=_TEXTS, subject=st.none() | _TEXTS, items=st.lists(_items(), min_size=1, max_size=5))
def test_la_carga_se_lee_igual_que_se_firmo_y_sin_float(name, subject, items):
    proposal = QuoteProposal(
        title=f"Crear presupuesto para {name}",
        summary="Resumen.",
        customer_id=None,
        customer_name=name,
        subject=subject,
        lines=tuple(items),
    )

    payload = proposal.to_payload()
    read = read_proposal(json.loads(json.dumps(payload)))

    assert read is not None
    assert read.to_payload() == payload
    assert not any(isinstance(value, float) for value in _leaves(payload))


def _leaves(node: JsonValue):
    if isinstance(node, dict):
        for value in node.values():
            yield from _leaves(value)
    elif isinstance(node, list):
        for value in node:
            yield from _leaves(value)
    else:
        yield node


@pytest.mark.owasp("A08")
@pytest.mark.parametrize(
    "change",
    [
        {"format": 2},
        {"lines": []},
        {"lines": [{}]},
        {"lines": "nada"},
        {"customer": None},
        {"title": ""},
    ],
)
def test_una_carga_que_no_se_entiende_no_se_ensena_ni_se_confirma(change):
    setup = Setup(*TWELVE_PRICES)
    payload = {**setup.propose().to_payload(), **change}

    assert read_proposal(payload) is None


# ---------------------------------------------------------------- confirmar


@pytest.mark.req("RF-PR-03")
def test_confirmar_crea_el_borrador_con_lo_que_se_vio_y_deja_el_rastro():
    setup = Setup(*TWELVE_PRICES)
    action = setup.pending(setup.propose(subject="Luz del salón"))

    result = setup.execute(action)

    [quote] = setup.quotes
    [line] = quote.current_version.lines
    assert result.result is not None
    assert (result.result.kind, result.result.id) == (ExecutionResultKind.QUOTE, quote.id)
    assert quote.status is QuoteStatus.DRAFT
    assert quote.customer_id == setup.customer_id
    assert quote.current_version.subject == "Luz del salón"
    assert (line.unit_price, line.quantity.value) == (Money.of("45.00"), Decimal(3))
    assert line.price_source.sample_count == 12
    [event] = setup.factory.state.audit_events.values()
    assert (event.event_type, event.actor, event.subject_id) == (
        AuditEventType.QUOTE_CREATED,
        AuditActor.AGENT_CONFIRMED,
        quote.id,
    )
    assert event.details["pending_action_id"] == action.id
    assert event.user_id == USER.user_id


@pytest.mark.owasp("LLM06")
def test_confirmar_dos_veces_crea_un_solo_presupuesto():
    setup = Setup(*TWELVE_PRICES)
    action = setup.pending(setup.propose())

    first = setup.execute(action)
    second = setup.execute(action)

    assert second == first
    assert len(setup.quotes) == 1
    assert len(setup.factory.state.audit_events) == 1


def test_leer_la_propuesta_confirmada_da_el_numero_del_presupuesto():
    setup = Setup(*TWELVE_PRICES)
    action = setup.pending(setup.propose())
    read = GetPendingAction(setup.factory)

    before = asyncio.run(read.execute(USER, action.id))
    setup.execute(action)
    after = asyncio.run(read.execute(USER, action.id))

    assert before.result_number is None
    assert after.result_number == str(setup.quotes[0].number) == "P-2026-0001"


def test_el_cliente_nuevo_se_crea_al_confirmar_solo_con_el_nombre():
    setup = Setup(*TWELVE_PRICES, customer=None)
    action = setup.pending(setup.propose(customer="Bernardo Quintana"))
    assert setup.customers == []

    setup.execute(action)

    [customer] = setup.customers
    assert (customer.name, customer.tax_id, customer.address) == ("Bernardo Quintana", None, None)
    assert setup.quotes[0].customer_id == customer.id


def test_si_el_precio_ha_cambiado_la_propuesta_no_esta_al_dia_y_no_se_guarda_nada():
    setup = Setup(*TWELVE_PRICES)
    action = setup.pending(setup.propose())
    with_price_history(setup.factory, *TWELVE_PRICES, "60.00", today=TODAY)

    with pytest.raises(StaleProposalError):
        setup.execute(action)

    setup.assert_nothing_saved(action, customers=1)


def test_si_aparece_un_cliente_parecido_el_nuevo_ya_no_se_crea():
    setup = Setup(*TWELVE_PRICES, customer=None)
    action = setup.pending(setup.propose(customer="Bernardo Quintana"))
    asyncio.run(add_named_customer(setup.factory, TENANT, "Bernardo Quintana"))

    with pytest.raises(StaleProposalError):
        setup.execute(action)

    setup.assert_nothing_saved(action, customers=1)


def test_si_el_cliente_ya_no_se_llama_igual_no_se_guarda_nada():
    setup = Setup(*TWELVE_PRICES)
    proposal = setup.propose()
    renamed = QuoteProposal(
        title=proposal.title,
        summary=proposal.summary,
        customer_id=proposal.customer_id,
        customer_name="Ana Gil Antigua",
        subject=None,
        lines=proposal.lines,
    )
    action = setup.pending(renamed)

    with pytest.raises(StaleProposalError):
        setup.execute(action)

    setup.assert_nothing_saved(action, customers=1)


def test_si_el_presupuesto_parecido_ya_no_esta_no_se_guarda_nada():
    setup = Setup(*TWELVE_PRICES)
    assert setup.customer_id is not None
    cited = asyncio.run(
        add_quote(
            setup.factory,
            TENANT,
            setup.customer_id,
            version=draft_version(1, quote_line("52.00", description=LIGHT_POINT, unit="ud")),
        )
    )
    action = setup.pending(setup.propose(similar_quote=(PriceReferenceKind.QUOTE, cited.id)))
    del setup.factory.state.quotes[QuoteId(cited.id)]

    with pytest.raises(StaleProposalError):
        setup.execute(action)

    setup.assert_nothing_saved(action, customers=1)


def test_caducada_no_crea_nada():
    setup = Setup(*TWELVE_PRICES)
    action = setup.pending(setup.propose())
    setup.clock.advance(timedelta(days=2))

    with pytest.raises(PendingActionExpiredError):
        setup.execute(action)

    assert setup.quotes == []
