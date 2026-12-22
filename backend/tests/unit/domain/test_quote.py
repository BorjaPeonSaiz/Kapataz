"""Presupuestos: versiones, estados, envío, origen del precio y totales.

RF-PR-01 a RF-PR-08, RN-06, RN-07, RN-F-13 y ADR-034, con las decisiones D1 a
D5 de ``docs/07-diseno-presupuestos.md`` §15 (Borja, 10/12/2026).
"""

import dataclasses
from datetime import UTC, date, datetime, timedelta
from itertools import count
from uuid import uuid4

import pytest

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.codes import LineOrigin, RecipientType
from kapataz.domain.billing.errors import (
    InvalidAmountError,
    InvalidQuoteError,
    InvalidQuoteTransitionError,
    MissingQuoteData,
    QuoteModifiedError,
    QuoteNotEditableError,
    QuoteNotReadyToSendError,
    UnsentQuoteVersionError,
)
from kapataz.domain.billing.ids import QuoteId, QuoteLineId, QuoteVersionId
from kapataz.domain.billing.numbering import DocumentNumber
from kapataz.domain.billing.party import PartyCopy, SentParties
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.billing.quote import (
    DEFAULT_VALIDITY_DAYS,
    MAX_CONDITIONS_LENGTH,
    PriceReferenceKind,
    PriceSource,
    PriceSourceKind,
    Quote,
    QuoteLine,
    QuoteStatus,
    QuoteVersion,
    quote_totals,
)
from kapataz.domain.billing.tax import TaxRate
from kapataz.domain.billing.works_vat import VatRateReason, material_share
from kapataz.domain.catalog.usual_price import usual_price
from kapataz.domain.customers.model import CustomerId
from kapataz.infrastructure.clock import FrozenClock
from tests.unit.domain.billing_factories import SENT_PARTIES, money

# 18/11/2026 a las 10:00 en Madrid.
NOW = datetime(2026, 11, 18, 9, tzinfo=UTC)
TODAY = date(2026, 11, 18)
CUSTOMER = CustomerId(uuid4())


def quote_line(price: str | None = "45.00", quantity: str = "3", **kwargs: object) -> QuoteLine:
    source = PriceSource.manual() if price is not None else PriceSource.none()
    values: dict[str, object] = {
        "id": QuoteLineId(uuid4()),
        "description": "Punto de luz",
        "quantity": Quantity.of(quantity),
        "unit_price": None if price is None else money(price),
        "price_source": source,
    } | kwargs
    return QuoteLine(**values)  # type: ignore[arg-type]


def version(number: int = 1, *lines: QuoteLine, **kwargs: object) -> QuoteVersion:
    values: dict[str, object] = {
        "id": QuoteVersionId(uuid4()),
        "version": number,
        "lines": lines or (quote_line(),),
        "recipient_type": RecipientType.PRIVATE,
        "dwelling_over_two_years": True,
        "valid_until": None,
        "created_at": NOW,
    } | kwargs
    return QuoteVersion(**values)  # type: ignore[arg-type]


def sent_version(number: int = 1, *lines: QuoteLine, at: datetime = NOW) -> QuoteVersion:
    return version(
        number,
        *lines,
        created_at=at,
        sent_at=at,
        valid_until=at.date() + timedelta(days=DEFAULT_VALIDITY_DAYS),
    )


def draft(*versions: QuoteVersion) -> Quote:
    return Quote(
        id=QuoteId(uuid4()),
        tenant_id=TenantId(uuid4()),
        customer_id=CUSTOMER,
        number=DocumentNumber.parse("P-2026-0001"),
        status=QuoteStatus.DRAFT,
        versions=versions or (version(),),
        created_at=NOW,
    )


def quote(status: QuoteStatus = QuoteStatus.DRAFT) -> Quote:
    """Un presupuesto de una versión en ``status``, con la versión enviada si no es borrador."""
    if status is QuoteStatus.DRAFT:
        return draft()
    return dataclasses.replace(draft(), status=status, versions=(sent_version(),))


def clock(at: datetime = NOW) -> FrozenClock:
    return FrozenClock(at)


# ------------------------------------------------------------------ estados


@pytest.mark.req("RF-PR-04")
def test_ciclo_completo_de_estados():
    sent = draft().send(clock=clock(), parties=SENT_PARTIES)
    assert sent.status is QuoteStatus.SENT
    accepted = sent.accept()
    assert accepted.is_billable
    partially = accepted.mark_partially_invoiced()
    assert partially.status is QuoteStatus.PARTIALLY_INVOICED
    assert partially.mark_partially_invoiced().is_billable
    assert partially.mark_invoiced().status is QuoteStatus.INVOICED
    assert accepted.mark_invoiced().status is QuoteStatus.INVOICED
    assert sent.reject().status is QuoteStatus.REJECTED


@pytest.mark.req("RF-PR-07")
@pytest.mark.parametrize(
    "status",
    [QuoteStatus.DRAFT, QuoteStatus.SENT, QuoteStatus.REJECTED, QuoteStatus.EXPIRED],
)
def test_solo_se_factura_un_presupuesto_aceptado(status):
    pending = quote(status)
    assert not pending.is_billable
    with pytest.raises(InvalidQuoteTransitionError):
        pending.mark_invoiced()


@pytest.mark.req("RF-PR-04")
@pytest.mark.parametrize(
    ("status", "transition"),
    [
        (QuoteStatus.DRAFT, Quote.accept),
        (QuoteStatus.DRAFT, Quote.reject),
        (QuoteStatus.SENT, lambda q: q.send(clock=clock(), parties=SENT_PARTIES)),
        (QuoteStatus.INVOICED, Quote.mark_partially_invoiced),
        (QuoteStatus.REJECTED, Quote.accept),
        (QuoteStatus.ACCEPTED, Quote.reject),
    ],
)
def test_transiciones_no_permitidas(status, transition):
    with pytest.raises(InvalidQuoteTransitionError):
        transition(quote(status))


@pytest.mark.req("RF-PR-04")
def test_la_tarea_diaria_caduca_un_enviado_pasada_su_validez():
    sent = quote(QuoteStatus.SENT)
    last_day = sent.current_version.valid_until
    assert last_day == TODAY + timedelta(days=DEFAULT_VALIDITY_DAYS)
    end_of_last_day = datetime(2026, 12, 18, 22, 59, tzinfo=UTC)  # 23:59 en Madrid
    with pytest.raises(InvalidQuoteTransitionError):
        sent.expire(clock=clock(end_of_last_day))
    expired = sent.expire(clock=clock(end_of_last_day + timedelta(minutes=1)))
    assert expired.status is QuoteStatus.EXPIRED
    assert not quote(QuoteStatus.ACCEPTED).is_expired_on(date(2030, 1, 1))
    with pytest.raises(InvalidQuoteTransitionError):
        quote(QuoteStatus.ACCEPTED).expire(clock=clock(datetime(2030, 1, 1, tzinfo=UTC)))


# ------------------------------------------------------------------ alta y número


@pytest.mark.req("RF-PR-05")
def test_el_borrador_nace_numerado_con_el_ano_en_curso():
    created = Quote.create_draft(
        id=QuoteId(uuid4()),
        tenant_id=TenantId(uuid4()),
        customer_id=CUSTOMER,
        number=DocumentNumber.parse("P-2026-0014"),
        version=version(),
        clock=clock(),
    )
    assert created.status is QuoteStatus.DRAFT
    assert str(created.number) == "P-2026-0014"
    assert created.created_at == NOW
    assert created.lock_version == 0


@pytest.mark.req("RF-PR-05")
def test_el_numero_es_del_ano_de_espana():
    # 31/12/2026 a las 23:30 UTC ya es 2027 en Madrid.
    new_year = clock(datetime(2026, 12, 31, 23, 30, tzinfo=UTC))

    def create(number: str) -> Quote:
        return Quote.create_draft(
            id=QuoteId(uuid4()),
            tenant_id=TenantId(uuid4()),
            customer_id=CUSTOMER,
            number=DocumentNumber.parse(number),
            version=version(),
            clock=new_year,
        )

    with pytest.raises(InvalidQuoteError):
        create("P-2026-0001")
    assert create("P-2027-0001").number.year == 2027


@pytest.mark.req("RF-PR-04")
@pytest.mark.parametrize("first", [version(2), sent_version()])
def test_un_presupuesto_nuevo_empieza_por_la_version_1_sin_enviar(first):
    with pytest.raises(InvalidQuoteError):
        Quote.create_draft(
            id=QuoteId(uuid4()),
            tenant_id=TenantId(uuid4()),
            customer_id=CUSTOMER,
            number=DocumentNumber.parse("P-2026-0001"),
            version=first,
            clock=clock(),
        )


# ------------------------------------------------------------------ enviar: D1, D2 y D5


@pytest.mark.req("RF-PR-08")
@pytest.mark.req("RF-PR-04")
def test_enviar_fija_la_version_con_su_fecha_y_su_validez_desde_ese_dia():
    later = NOW + timedelta(days=5)
    drafted = draft(version(validity_days=15))
    assert drafted.current_version.valid_until is None
    assert drafted.current_version.valid_until_if_sent_on(TODAY) == date(2026, 12, 3)

    sent = drafted.send(clock=clock(later), parties=SENT_PARTIES)

    current = sent.current_version
    assert current.sent_at == later
    assert current.valid_until == date(2026, 11, 23) + timedelta(days=15)
    assert sent.versions[0].lines == drafted.versions[0].lines


@pytest.mark.req("RF-PR-04")
def test_la_validez_por_defecto_es_de_30_dias():
    assert version().validity_days == DEFAULT_VALIDITY_DAYS == 30
    for days in (0, 366):
        with pytest.raises(InvalidQuoteError):
            version(validity_days=days)


@pytest.mark.req("RF-PR-04")
def test_un_borrador_no_tiene_fecha_de_validez():
    with pytest.raises(InvalidQuoteError):
        version(valid_until=TODAY)


@pytest.mark.req("RF-PR-04")
def test_una_version_enviada_vale_desde_el_dia_del_envio():
    with pytest.raises(InvalidQuoteError):
        version(sent_at=NOW, valid_until=TODAY)
    with pytest.raises(InvalidQuoteError):
        version(sent_at=NOW - timedelta(seconds=1), valid_until=TODAY + timedelta(days=30))
    with pytest.raises(InvalidQuoteError):
        version(sent_at=datetime(2026, 11, 18, 9), valid_until=TODAY + timedelta(days=30))  # noqa: DTZ001


@pytest.mark.req("RN-06")
@pytest.mark.req("RF-PR-04")
def test_no_se_envia_sin_lo_que_falta_y_se_dice_que_falta():
    unpriced_a, unpriced_b = quote_line(None), quote_line(None, description="Enchufe")
    incomplete = draft(version(1, quote_line(), unpriced_a, unpriced_b, recipient_type=None))
    with pytest.raises(QuoteNotReadyToSendError) as raised:
        incomplete.send(clock=clock(), parties=SENT_PARTIES)
    assert raised.value.missing == (
        MissingQuoteData(MissingQuoteData.LINE_PRICE, unpriced_a.id),
        MissingQuoteData(MissingQuoteData.LINE_PRICE, unpriced_b.id),
        MissingQuoteData(MissingQuoteData.RECIPIENT_TYPE),
    )
    # El mensaje lleva los códigos, nunca el concepto de una línea.
    assert "Enchufe" not in str(raised.value)
    assert raised.value.slug == "faltan-datos-para-enviar"


@pytest.mark.req("RN-F-13")
@pytest.mark.req("RF-PR-04")
def test_con_un_particular_hace_falta_la_vivienda_para_enviar():
    no_dwelling = draft(version(dwelling_over_two_years=None))
    with pytest.raises(QuoteNotReadyToSendError) as raised:
        no_dwelling.send(clock=clock(), parties=SENT_PARTIES)
    assert raised.value.missing == (MissingQuoteData(MissingQuoteData.DWELLING),)
    business = draft(version(recipient_type=RecipientType.BUSINESS, dwelling_over_two_years=None))
    assert business.send(clock=clock(), parties=SENT_PARTIES).status is QuoteStatus.SENT


@pytest.mark.req("RF-PR-04")
def test_no_se_envia_un_presupuesto_sin_lineas():
    with pytest.raises(QuoteNotReadyToSendError) as raised:
        draft(dataclasses.replace(version(), lines=())).send(clock=clock(), parties=SENT_PARTIES)
    assert raised.value.missing == (MissingQuoteData(MissingQuoteData.LINES),)


@pytest.mark.req("RF-PR-08")
@pytest.mark.req("RF-CF-01")
def test_sin_mis_datos_no_se_envia_y_el_emisor_sale_con_lo_que_falta():
    # Sin emisor, el PDF enviado no diría nunca de quién es (docs/07 §6.2).
    unpriced = quote_line(None)
    incomplete = draft(version(1, unpriced))
    no_issuer = SentParties(recipient=PartyCopy("Cliente Ejemplo"))
    with pytest.raises(QuoteNotReadyToSendError) as raised:
        incomplete.send(clock=clock(), parties=no_issuer)
    assert raised.value.missing == (
        MissingQuoteData(MissingQuoteData.LINE_PRICE, unpriced.id),
        MissingQuoteData(MissingQuoteData.ISSUER),
    )
    assert incomplete.missing_to_send(has_issuer=True) == raised.value.missing[:1]
    assert draft().missing_to_send(has_issuer=True) == ()


@pytest.mark.req("RN-06")
def test_un_precio_0_puesto_a_proposito_se_envia():
    free = draft(version(1, quote_line("0.00")))
    assert free.send(clock=clock(), parties=SENT_PARTIES).status is QuoteStatus.SENT


@pytest.mark.req("RF-PR-04")
def test_el_dato_que_falta_es_de_una_lista_cerrada():
    with pytest.raises(ValueError, match="otro"):
        MissingQuoteData("otro")
    with pytest.raises(ValueError, match="línea"):
        MissingQuoteData(MissingQuoteData.LINE_PRICE)
    with pytest.raises(ValueError, match="línea"):
        MissingQuoteData(MissingQuoteData.LINES, QuoteLineId(uuid4()))


# ------------------------------------------------------------------ versiones y D4


@pytest.mark.req("RF-PR-04")
def test_editar_un_borrador_sustituye_su_version():
    revised = draft().revise(version(1, quote_line("50.00")))
    assert len(revised.versions) == 1
    assert revised.current_version.base == money("150.00")


@pytest.mark.req("RF-PR-04")
def test_modificar_un_enviado_crea_una_version_nueva_y_la_enviada_no_cambia():
    sent = quote(QuoteStatus.SENT)
    assert sent.revision_number == 2
    revised = sent.revise(version(2, quote_line("50.00"), created_at=NOW + timedelta(hours=1)))
    assert [v.version for v in revised.versions] == [1, 2]
    assert revised.status is QuoteStatus.DRAFT
    assert revised.versions[0] == sent.versions[0]
    assert revised.has_unsent_version
    assert revised.last_sent_version == sent.versions[0]


@pytest.mark.req("RF-PR-04")
def test_con_una_version_nueva_sin_enviar_no_se_acepta_ni_se_rechaza():
    revised = quote(QuoteStatus.SENT).revise(version(2, created_at=NOW + timedelta(hours=1)))
    for transition in (Quote.accept, Quote.reject):
        with pytest.raises(UnsentQuoteVersionError):
            transition(revised)


@pytest.mark.req("RF-PR-04")
def test_descartar_la_version_nueva_vuelve_a_la_enviada():
    sent = quote(QuoteStatus.SENT)
    revised = sent.revise(version(2, created_at=NOW + timedelta(hours=1)))
    back = revised.discard_new_version()
    assert back == sent
    assert back.accept().status is QuoteStatus.ACCEPTED


@pytest.mark.req("RF-PR-04")
@pytest.mark.parametrize("status", [QuoteStatus.DRAFT, QuoteStatus.SENT, QuoteStatus.ACCEPTED])
def test_solo_se_descarta_una_version_nueva_sobre_una_enviada(status):
    # La versión 1 de un borrador no se descarta: sería borrar el presupuesto (P3).
    with pytest.raises(InvalidQuoteTransitionError):
        quote(status).discard_new_version()


@pytest.mark.req("RF-PR-04")
def test_enviar_la_version_nueva_la_hace_la_vigente():
    later = NOW + timedelta(days=2)
    revised = quote(QuoteStatus.SENT).revise(version(2, created_at=NOW + timedelta(hours=1)))
    sent_again = revised.send(clock=clock(later), parties=SENT_PARTIES)
    assert sent_again.status is QuoteStatus.SENT
    assert sent_again.current_version.sent_at == later
    assert not sent_again.has_unsent_version


@pytest.mark.req("RF-PR-04")
def test_la_version_nueva_lleva_el_numero_siguiente_y_sin_enviar():
    with pytest.raises(InvalidQuoteError):
        quote(QuoteStatus.SENT).revise(version(1))
    with pytest.raises(InvalidQuoteError):
        quote(QuoteStatus.SENT).revise(sent_version(2))


@pytest.mark.req("RF-FA-12")
@pytest.mark.parametrize(
    "status", [QuoteStatus.ACCEPTED, QuoteStatus.INVOICED, QuoteStatus.REJECTED]
)
def test_un_aceptado_no_se_edita(status):
    with pytest.raises(QuoteNotEditableError):
        quote(status).revise(version(1))


@pytest.mark.req("RF-PR-04")
def test_editar_el_borrador_de_una_segunda_version_conserva_la_primera():
    second = quote(QuoteStatus.SENT).revise(version(2, created_at=NOW + timedelta(hours=1)))
    first = second.versions[0]
    edited = second.revise(version(2, quote_line("50.00"), created_at=NOW + timedelta(hours=2)))
    assert [v.version for v in edited.versions] == [1, 2]
    assert edited.versions[0] == first
    assert edited.current_version.base == money("150.00")


@pytest.mark.req("RF-PR-04")
def test_el_estado_y_los_envios_no_se_contradicen():
    with pytest.raises(InvalidQuoteError):
        dataclasses.replace(draft(), status=QuoteStatus.SENT)
    with pytest.raises(InvalidQuoteError):
        draft(sent_version())
    with pytest.raises(InvalidQuoteError):
        draft(version(1), version(2))
    with pytest.raises(InvalidQuoteError):
        # La versión 2 no se crea antes de enviar la 1.
        draft(sent_version(at=NOW), version(2, created_at=NOW - timedelta(minutes=1)))


@pytest.mark.req("RF-PR-04")
def test_versiones_no_validas():
    repeated = quote_line()
    with pytest.raises(InvalidQuoteError):
        version(1, repeated, repeated)
    with pytest.raises(InvalidQuoteError):
        version(0)
    with pytest.raises(InvalidQuoteError):
        version(created_at=datetime(2026, 1, 1))  # noqa: DTZ001
    with pytest.raises(InvalidQuoteError):
        draft(version(2))
    with pytest.raises(InvalidQuoteError):
        dataclasses.replace(draft(), versions=())
    with pytest.raises(InvalidQuoteError):
        dataclasses.replace(draft(), created_at=datetime(2026, 1, 1))  # noqa: DTZ001
    with pytest.raises(InvalidQuoteError):
        dataclasses.replace(draft(), lock_version=-1)


# ------------------------------------------------------------------ bloqueo optimista


@pytest.mark.req("RF-PR-04")
def test_un_cambio_sobre_una_copia_antigua_se_rechaza():
    stored = dataclasses.replace(draft(), lock_version=4)
    stored.ensure_lock_version(4)
    with pytest.raises(QuoteModifiedError):
        stored.ensure_lock_version(3)


# ------------------------------------------------------------------ duplicar


@pytest.mark.req("RN-06")
@pytest.mark.req("RF-PR-01")
def test_duplicar_crea_un_borrador_que_cita_el_presupuesto_de_origen():
    source = dataclasses.replace(
        quote(QuoteStatus.ACCEPTED),
        versions=(sent_version(1, quote_line(unit="ud"), quote_line("0.00")),),
    )
    with_unpriced = draft(
        version(1, quote_line(), quote_line(None), subject="Reforma de baño", validity_days=10)
    )
    ids = (QuoteLineId(uuid4()) for _ in count())

    copy = source.duplicate(
        id=QuoteId(uuid4()),
        number=DocumentNumber.parse("P-2026-0002"),
        customer_id=CUSTOMER,
        version_id=QuoteVersionId(uuid4()),
        new_line_id=lambda: next(ids),
        clock=clock(NOW + timedelta(days=1)),
    )

    assert copy.status is QuoteStatus.DRAFT
    assert copy.id != source.id
    lines = copy.current_version.lines
    assert all(
        line.price_source == PriceSource.similar_quote(PriceReferenceKind.QUOTE, source.id)
        for line in lines
    )
    assert [line.unit_price for line in lines] == [money("45.00"), money("0.00")]
    assert lines[0].unit == "ud"
    assert {line.id for line in lines}.isdisjoint(
        {line.id for line in source.current_version.lines}
    )
    assert copy.current_version.valid_until is None
    assert copy.current_version.recipient_type is RecipientType.PRIVATE
    assert source.status is QuoteStatus.ACCEPTED

    other = with_unpriced.duplicate(
        id=QuoteId(uuid4()),
        number=DocumentNumber.parse("P-2026-0003"),
        customer_id=CustomerId(uuid4()),
        version_id=QuoteVersionId(uuid4()),
        new_line_id=lambda: next(ids),
        clock=clock(),
    )
    copied = other.current_version
    assert copied.lines[1].price_source.kind is PriceSourceKind.NONE
    # El destinatario y la vivienda son de la obra: con otro cliente no se copian.
    assert (copied.recipient_type, copied.dwelling_over_two_years) == (None, None)
    assert (copied.subject, copied.validity_days) == ("Reforma de baño", 10)


# ------------------------------------------------------------------ líneas y origen del precio


@pytest.mark.req("RN-06")
def test_linea_sin_origen_queda_sin_precio():
    unpriced = quote_line(None)
    assert unpriced.priced_base is None
    with pytest.raises(InvalidQuoteError):
        unpriced.to_invoice_line()
    with pytest.raises(InvalidQuoteError):
        quote_line("45.00", price_source=PriceSource.none())
    with pytest.raises(InvalidQuoteError):
        quote_line(None, price_source=PriceSource.manual())


def _median(**changes: object) -> PriceSource:
    values: dict[str, object] = {
        "kind": PriceSourceKind.HISTORY_MEDIAN,
        "sample_count": 12,
        "minimum": money("38.00"),
        "maximum": money("52.00"),
        "excluded_count": 1,
    } | changes
    return PriceSource(**values)  # type: ignore[arg-type]


@pytest.mark.req("RN-06")
@pytest.mark.req("RN-07")
@pytest.mark.parametrize(
    "build",
    [
        lambda: PriceSource(kind=PriceSourceKind.CATALOG),
        lambda: PriceSource(kind=PriceSourceKind.SIMILAR_QUOTE, reference_id=uuid4()),
        lambda: PriceSource(
            kind=PriceSourceKind.SIMILAR_QUOTE,
            reference_id=uuid4(),
            reference_kind=PriceReferenceKind.CATALOG_ITEM,
        ),
        lambda: PriceSource(
            kind=PriceSourceKind.CATALOG,
            reference_id=uuid4(),
            reference_kind=PriceReferenceKind.QUOTE,
        ),
        lambda: PriceSource(kind=PriceSourceKind.MANUAL, reference_id=uuid4()),
        lambda: PriceSource(kind=PriceSourceKind.MANUAL, reference_kind=PriceReferenceKind.QUOTE),
        lambda: PriceSource(kind=PriceSourceKind.HISTORY_MEDIAN),
        lambda: _median(sample_count=2),
        lambda: _median(minimum=None),
        lambda: _median(excluded_count=None),
        lambda: _median(excluded_count=-1),
        lambda: _median(minimum=money("60.00")),
        lambda: _median(minimum=money("0.00")),
        lambda: PriceSource(kind=PriceSourceKind.MANUAL, sample_count=5),
    ],
)
def test_origen_del_precio_no_valido(build):
    with pytest.raises(InvalidQuoteError):
        build()


@pytest.mark.req("RN-06")
@pytest.mark.req("RN-07")
def test_origenes_del_precio_validos():
    item_id, quote_id = uuid4(), uuid4()
    assert _median().sample_count == 12
    assert PriceSource.catalog(item_id).reference_kind is PriceReferenceKind.CATALOG_ITEM
    historical = PriceSource.similar_quote(PriceReferenceKind.HISTORICAL_QUOTE, quote_id)
    assert (historical.reference_id, historical.reference_kind) == (
        quote_id,
        PriceReferenceKind.HISTORICAL_QUOTE,
    )
    usual = usual_price([money("40.00"), money("45.00"), money("50.00"), money("500.00")])
    assert usual is not None
    from_usual = PriceSource.history_median(usual)
    assert (from_usual.sample_count, from_usual.excluded_count) == (3, 1)
    assert (from_usual.minimum, from_usual.maximum) == (money("40.00"), money("50.00"))


@pytest.mark.req("RN-07")
def test_el_precio_de_la_mediana_esta_en_su_rango():
    assert quote_line("45.00", price_source=_median()).unit_price == money("45.00")
    with pytest.raises(InvalidQuoteError):
        quote_line("60.00", price_source=_median())


@pytest.mark.req("RF-PR-01")
@pytest.mark.parametrize("unit", ["", " ud", "x" * 21, "u\nd"])
def test_unidad_de_linea_no_valida(unit):
    with pytest.raises(InvalidQuoteError):
        quote_line(unit=unit)


@pytest.mark.req("RF-FA-03")
def test_la_linea_del_presupuesto_pasa_a_la_factura_citandola():
    source = quote_line("45.00", discount=Percentage.of("10"), is_material=True)
    invoice_line = source.to_invoice_line()
    assert invoice_line.origin is LineOrigin.QUOTE
    assert invoice_line.quote_line_id == source.id
    assert invoice_line.base == source.priced_base == money("121.50")
    assert invoice_line.is_material


@pytest.mark.req("RF-PR-04")
@pytest.mark.parametrize(
    "kwargs",
    [{"description": ""}, {"description": " x"}, {"is_material": True, "outside_works": True}],
)
def test_lineas_de_presupuesto_no_validas(kwargs):
    with pytest.raises(InvalidQuoteError):
        quote_line(**kwargs)


@pytest.mark.req("RF-PR-04")
def test_descripcion_de_linea_de_presupuesto_de_1000_caracteres():
    assert len(quote_line(description="x" * 1000).description) == 1000
    with pytest.raises(InvalidQuoteError):
        quote_line(description="x" * 1001)


@pytest.mark.req("RF-PR-06")
def test_asunto_y_condiciones():
    conditions = "Forma de pago: 50 % al empezar.\nGarantía: un año."
    current = version(subject="Reforma de baño", conditions=conditions)
    assert current.conditions == conditions
    assert "Reforma" not in repr(current)
    assert len(version(conditions="x" * MAX_CONDITIONS_LENGTH).conditions or "") == 2000
    bad: list[dict[str, object]] = [
        {"subject": "Dos\nlíneas"},
        {"subject": "x" * 201},
        {"conditions": "a\rb"},
    ]
    for kwargs in bad:
        with pytest.raises(InvalidQuoteError):
            version(1, **kwargs)
    with pytest.raises(InvalidQuoteError):
        version(conditions="x" * (MAX_CONDITIONS_LENGTH + 1))


@pytest.mark.req("RN-01")
def test_importes_del_presupuesto_por_encima_del_maximo():
    with pytest.raises(InvalidAmountError):
        quote_line("20000000.00", "2")
    big = quote_line("20000000.00", "1")
    other = quote_line("20000000.00", "1")
    with pytest.raises(InvalidAmountError):
        version(1, big, other)


# ------------------------------------------------------------------ totales y RN-F-13


@pytest.mark.req("RN-F-13")
def test_base_presupuestada_con_lineas_con_precio():
    current = version(1, quote_line("45.00"), quote_line(None), quote_line("10.00", "1"))
    assert current.base == money("145.00")


@pytest.mark.req("RN-F-13")
def test_el_40_con_las_lineas_del_presupuesto():
    current = version(
        1,
        quote_line("3000.00", "1"),
        quote_line("1800.00", "1", is_material=True),
        quote_line("600.00", "1", outside_works=True),
        quote_line(None),
    )
    result = material_share(current.lines)
    assert (result.works_base, result.material_base) == (money("4800.00"), money("1800.00"))


@pytest.mark.req("RN-F-13")
@pytest.mark.req("RN-02")
def test_totales_con_la_obra_al_10_y_lo_de_fuera_al_21():
    current = version(
        1,
        quote_line("8000.00", "1"),
        quote_line("1200.00", "1", outside_works=True),
        quote_line(None),
    )
    totals = quote_totals(current)
    assert totals.vat is not None
    assert totals.vat.rate == TaxRate.reduced()
    rows = [(row.treatment.rate, row.base, row.tax) for row in totals.breakdown]
    assert rows == [
        (TaxRate.reduced(), money("8000.00"), money("800.00")),
        (TaxRate.general(), money("1200.00"), money("252.00")),
    ]
    assert (totals.base, totals.tax, totals.total) == (
        money("9200.00"),
        money("1052.00"),
        money("10252.00"),
    )
    assert totals.unpriced_lines == 1
    assert not totals.is_complete


@pytest.mark.req("RN-F-13")
def test_con_la_obra_al_21_sale_una_sola_fila():
    current = version(
        1,
        quote_line("100.00", "1"),
        quote_line("50.00", "1", outside_works=True),
        recipient_type=RecipientType.BUSINESS,
        dwelling_over_two_years=None,
    )
    totals = quote_totals(current)
    assert totals.vat is not None
    assert totals.vat.reasons == (VatRateReason.RECIPIENT_NOT_ELIGIBLE,)
    assert [(row.base, row.tax) for row in totals.breakdown] == [(money("150.00"), money("31.50"))]
    assert totals.is_complete


@pytest.mark.req("RN-F-13")
@pytest.mark.parametrize(
    ("recipient", "dwelling"), [(None, None), (None, True), (RecipientType.COMMUNITY, None)]
)
def test_sin_destinatario_o_vivienda_el_iva_queda_pendiente(recipient, dwelling):
    current = version(recipient_type=recipient, dwelling_over_two_years=dwelling)
    totals = quote_totals(current)
    assert current.vat_pending
    assert totals.vat_pending
    assert (totals.tax, totals.total, totals.breakdown) == (None, None, ())
    assert totals.base == money("135.00")


@pytest.mark.req("RN-F-13")
def test_el_material_por_encima_del_40_lleva_la_obra_al_21():
    current = version(1, quote_line("500.00", "1"), quote_line("500.00", "1", is_material=True))
    totals = quote_totals(current)
    assert totals.vat is not None
    assert totals.vat.reasons == (VatRateReason.MATERIAL_OVER_LIMIT,)
    assert totals.tax == money("210.00")


@pytest.mark.req("RN-F-13")
def test_un_presupuesto_vacio_suma_cero():
    totals = quote_totals(dataclasses.replace(version(), lines=()))
    assert (totals.base, totals.tax, totals.total) == (money("0.00"),) * 3
