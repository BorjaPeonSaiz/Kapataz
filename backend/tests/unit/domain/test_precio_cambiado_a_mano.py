"""Una línea con el precio cambiado a mano conserva el que se propuso (RN-06, ``docs/07`` §5.5).

La pantalla enseña «Cambiado por ti. Antes: …» con la propuesta sustituida:
su precio y su origen. Decisión del hilo principal en la fase 2.0b del Bloque 7.
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from kapataz.domain.billing.errors import InvalidQuoteError
from kapataz.domain.billing.ids import QuoteId, QuoteLineId, QuoteVersionId
from kapataz.domain.billing.numbering import DocumentNumber
from kapataz.domain.billing.quote import (
    PriceReferenceKind,
    PriceSource,
    PriceSourceKind,
    ReplacedProposal,
)
from kapataz.domain.customers.model import CustomerId
from kapataz.infrastructure.clock import FrozenClock
from tests.unit.domain.billing_factories import SENT_PARTIES, money
from tests.unit.domain.test_quote import draft, quote_line, sent_version, version

NOW = datetime(2026, 11, 18, 9, tzinfo=UTC)
CATALOG = PriceSource.catalog(uuid4())
MEDIAN = PriceSource(
    kind=PriceSourceKind.HISTORY_MEDIAN,
    sample_count=12,
    minimum=money("38.00"),
    maximum=money("52.00"),
    excluded_count=1,
)


@pytest.mark.req("RN-06")
def test_cambiar_un_precio_propuesto_lo_pasa_a_mano_y_guarda_la_propuesta():
    line = quote_line("45.00", price_source=MEDIAN)

    changed = line.reprice(money("50.00"))

    assert changed.unit_price == money("50.00")
    assert changed.price_source == PriceSource.manual()
    assert changed.replaced_proposal == ReplacedProposal(unit_price=money("45.00"), source=MEDIAN)
    assert (changed.id, changed.description, changed.quantity) == (
        line.id,
        line.description,
        line.quantity,
    )


@pytest.mark.req("RN-06")
def test_volver_a_cambiarlo_conserva_la_propuesta_original():
    changed = quote_line("45.00", price_source=CATALOG).reprice(money("50.00"))

    again = changed.reprice(money("55.00"))

    assert again.price_source == PriceSource.manual()
    assert again.replaced_proposal == ReplacedProposal(unit_price=money("45.00"), source=CATALOG)


@pytest.mark.req("RN-06")
def test_el_mismo_precio_no_cambia_ni_el_origen():
    line = quote_line("45.00", price_source=CATALOG)

    assert line.reprice(money("45.00")) is line


@pytest.mark.req("RN-06")
def test_un_precio_a_mano_cambiado_no_deja_rastro_de_si_mismo():
    line = quote_line("45.00")

    changed = line.reprice(money("40.00"))

    assert changed.price_source == PriceSource.manual()
    assert changed.replaced_proposal is None


@pytest.mark.req("RN-06")
def test_quitar_el_precio_deja_la_linea_sin_origen_ni_rastro():
    changed = quote_line("45.00", price_source=MEDIAN).reprice(money("50.00"))

    cleared = changed.reprice(None)

    assert cleared.unit_price is None
    assert cleared.price_source == PriceSource.none()
    assert cleared.replaced_proposal is None


@pytest.mark.req("RN-06")
def test_poner_precio_a_una_linea_sin_precio_es_a_mano_sin_rastro():
    line = quote_line(None)

    priced = line.reprice(money("0.00"))

    assert priced.unit_price == money("0.00")
    assert priced.price_source == PriceSource.manual()
    assert priced.replaced_proposal is None


@pytest.mark.req("RN-06")
@pytest.mark.parametrize(
    "build",
    [
        # Solo un precio a mano sustituye a uno propuesto.
        lambda: quote_line(
            "45.00",
            price_source=CATALOG,
            replaced_proposal=ReplacedProposal(unit_price=money("40.00"), source=MEDIAN),
        ),
        # Lo sustituido es una propuesta, no otro precio a mano.
        lambda: ReplacedProposal(unit_price=money("40.00"), source=PriceSource.manual()),
        lambda: ReplacedProposal(unit_price=money("40.00"), source=PriceSource.none()),
        # La mediana propuesta estaba dentro de su rango.
        lambda: ReplacedProposal(unit_price=money("60.00"), source=MEDIAN),
        lambda: ReplacedProposal(unit_price=money("-1.00"), source=CATALOG),
    ],
)
def test_rastro_no_valido(build):
    with pytest.raises(InvalidQuoteError):
        build()


@pytest.mark.req("RN-06")
def test_duplicar_no_copia_el_rastro_porque_cita_el_presupuesto_de_origen():
    changed = quote_line("45.00", price_source=CATALOG).reprice(money("50.00"))
    source = draft(version(1, changed))
    sent = source.send(clock=FrozenClock(NOW), parties=SENT_PARTIES)

    copy = sent.duplicate(
        id=QuoteId(uuid4()),
        number=DocumentNumber.parse("P-2026-0002"),
        customer_id=CustomerId(uuid4()),
        version_id=QuoteVersionId(uuid4()),
        new_line_id=lambda: QuoteLineId(uuid4()),
        clock=FrozenClock(NOW + timedelta(days=1)),
    )

    [line] = copy.current_version.lines
    assert line.price_source == PriceSource.similar_quote(PriceReferenceKind.QUOTE, source.id)
    assert line.replaced_proposal is None
    # La versión enviada conserva su rastro.
    assert sent_version(1, changed).lines[0].replaced_proposal is not None
