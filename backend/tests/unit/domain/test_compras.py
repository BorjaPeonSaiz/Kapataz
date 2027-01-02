"""Compras: proveedor, documento de compra, total comprado y precio de coste (ADR-036).

RF-CM-02 (proveedores con NIF extranjero), RN-16 (solo las facturas suman, el
abono resta) y RF-CM-04 (el último precio de cada proveedor y unidad, sin
mediana).
"""

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.customers.errors import InvalidTaxIdError
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.unit_price import UnitPrice
from kapataz.domain.purchases.cost_price import (
    CostPrice,
    latest_cost_prices,
    net_unit_price,
)
from kapataz.domain.purchases.errors import (
    InvalidPurchaseError,
    InvalidSupplierError,
    InvalidSupplierMergeError,
)
from kapataz.domain.purchases.ids import PurchaseDocumentId, SupplierId
from kapataz.domain.purchases.model import (
    CostPriceKind,
    PurchaseDocument,
    PurchaseKind,
    PurchaseLine,
    PurchaseVatRow,
)
from kapataz.domain.purchases.supplier import Supplier, SupplierTaxId, SupplierTaxIdType
from kapataz.domain.purchases.totals import purchase_totals
from tests.unit.domain.document_factories import cost_prices_of

TENANT = TenantId(uuid4())
SUPPLIER_A = SupplierId(UUID(int=1))
SUPPLIER_B = SupplierId(UUID(int=2))
APPROVED = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)


def _line(
    description: str = "Cable 2,5 mm",
    *,
    unit: str | None = "m",
    price: str | None = "1.20",
    quantity: str | None = "100",
    amount: str | None = "120.00",
    discount: str | None = None,
    reference: str | None = None,
) -> PurchaseLine:
    return PurchaseLine(
        description=description,
        item_reference=reference,
        quantity=None if quantity is None else Quantity.of(quantity),
        unit=unit,
        unit_price=None if price is None else UnitPrice.of(price),
        discount=None if discount is None else Percentage.of(discount),
        amount=None if amount is None else Money.of(amount),
        vat_rate=Percentage.of(21),
    )


def _vat(base: str, tax: str, rate: int | None = 21) -> PurchaseVatRow:
    return PurchaseVatRow(
        rate=None if rate is None else Percentage.of(rate), base=Money.of(base), tax=Money.of(tax)
    )


def _purchase(
    kind: PurchaseKind = PurchaseKind.INVOICE,
    *,
    lines: tuple[PurchaseLine, ...] | None = None,
    vat: tuple[PurchaseVatRow, ...] | None = None,
    total: str | None = "145.20",
    number: str | None = "2026/118",
    supplier: SupplierId = SUPPLIER_A,
    issued: date = date(2026, 11, 12),
    approved: datetime = APPROVED,
) -> PurchaseDocument:
    return PurchaseDocument(
        id=PurchaseDocumentId(uuid4()),
        tenant_id=TENANT,
        source_document_id=SourceDocumentId(uuid4()),
        supplier_id=supplier,
        kind=kind,
        number=number,
        issue_date=issued,
        lines=(_line(),) if lines is None else lines,
        vat_breakdown=(_vat("120.00", "25.20"),) if vat is None else vat,
        withholding=None,
        printed_total=None if total is None else Money.of(total),
        approved_at=approved,
    )


# ----------------------------------------------------------------- proveedor


@pytest.mark.req("RF-CM-02")
@pytest.mark.parametrize(
    ("printed", "value", "kind", "country"),
    [
        ("B-12345674", "B12345674", SupplierTaxIdType.SPANISH_NIF, "ES"),
        ("ES B12345674", "B12345674", SupplierTaxIdType.SPANISH_NIF, "ES"),
        ("FR 12 345678901", "FR12345678901", SupplierTaxIdType.EU_VAT_NUMBER, "FR"),
        ("PT 123456789", "PT123456789", SupplierTaxIdType.EU_VAT_NUMBER, "PT"),
        # Grecia imprime «EL», pero su código de país es «GR».
        ("EL123456789", "EL123456789", SupplierTaxIdType.EU_VAT_NUMBER, "GR"),
        # Un NIF español mal leído o de fuera de la UE: sin país.
        ("12345678A", "12345678A", SupplierTaxIdType.OTHER, None),
        ("GB123456789", "GB123456789", SupplierTaxIdType.OTHER, None),
        ("ES12345678A", "ES12345678A", SupplierTaxIdType.OTHER, None),
        ("FR1", "FR1", SupplierTaxIdType.OTHER, None),
    ],
)
def test_nif_del_proveedor_espanol_europeo_u_otro(
    printed: str, value: str, kind: SupplierTaxIdType, country: str | None
) -> None:
    tax_id = SupplierTaxId.from_printed(printed)
    assert tax_id is not None
    assert (tax_id.value, tax_id.type, tax_id.country) == (value, kind, country)
    assert tax_id == SupplierTaxId(value)


@pytest.mark.req("RF-CM-02")
@pytest.mark.parametrize("printed", ["", " - ", "B1234567Ñ", "X" * 21])
def test_lo_que_no_parece_un_nif_no_es_identificador(printed: str) -> None:
    assert SupplierTaxId.from_printed(printed) is None


@pytest.mark.req("RF-CM-02")
@pytest.mark.parametrize("value", ["b12345674", "B-12345674", "ESB12345674", ""])
def test_el_nif_del_proveedor_va_normalizado(value: str) -> None:
    with pytest.raises(InvalidSupplierError):
        SupplierTaxId(value)


@pytest.mark.req("RF-CM-02")
def test_proveedor_y_sus_datos_personales_ocultos() -> None:
    supplier = Supplier(
        id=SUPPLIER_A,
        tenant_id=TENANT,
        name="Juana Pérez Gómez",
        tax_id=SupplierTaxId("12345678Z"),
        address="Calle Mayor 1, Santander",
        created_at=APPROVED,
    )
    shown = repr(supplier)
    for secret in ("Pérez", "12345678Z", "Mayor"):
        assert secret not in shown
    for bad in (" Juana", "", "x" * 121):
        with pytest.raises(InvalidSupplierError):
            replace(supplier, name=bad)
    with pytest.raises(InvalidSupplierError):
        replace(supplier, created_at=datetime(2026, 11, 20))  # noqa: DTZ001


def _supplier(**changes: object) -> Supplier:
    supplier = Supplier(
        id=SUPPLIER_A,
        tenant_id=TENANT,
        name="Suministros Pérez",
        tax_id=None,
        address=None,
        created_at=APPROVED,
    )
    return replace(supplier, **changes)  # type: ignore[arg-type]


@pytest.mark.req("RF-CM-02")
def test_al_fusionar_solo_toma_del_otro_lo_que_le_falta() -> None:
    complete = _supplier(
        id=SUPPLIER_B, name="Otro", tax_id=SupplierTaxId("B12345674"), address="Calle Mayor 1"
    )
    filled = _supplier().absorb(complete)
    assert filled == _supplier(tax_id=complete.tax_id, address=complete.address)

    own = _supplier(tax_id=SupplierTaxId("FR12345678901"), address="Rue 1")
    assert own.absorb(complete) == own


@pytest.mark.req("RF-CM-02")
def test_no_se_fusiona_consigo_mismo_ni_con_el_de_otra_cuenta() -> None:
    for other in (_supplier(), _supplier(id=SUPPLIER_B, tenant_id=TenantId(uuid4()))):
        with pytest.raises(InvalidSupplierMergeError):
            _supplier().absorb(other)


@pytest.mark.req("RF-CM-02")
def test_el_nif_que_escribe_el_usuario_se_normaliza_o_se_rechaza() -> None:
    assert SupplierTaxId.parse(" es-b12345674 ") == SupplierTaxId("B12345674")
    assert SupplierTaxId.parse("fr 12345678901").country == "FR"
    for bad in ("", "¿?", "A" * 21):
        with pytest.raises(InvalidTaxIdError):
            SupplierTaxId.parse(bad)


# ----------------------------------------------------------------- documento


@pytest.mark.req("RF-CM-01")
def test_un_albaran_sin_valorar_ni_total_ni_desglose_es_una_compra() -> None:
    note = _purchase(
        PurchaseKind.DELIVERY_NOTE,
        lines=(_line(price=None, amount=None),),
        vat=(),
        total=None,
    )
    assert note.total_amount == Money.zero()


@pytest.mark.req("RF-CM-01")
def test_una_oferta_puede_no_tener_numero() -> None:
    assert _purchase(PurchaseKind.OFFER, number=None).number is None


@pytest.mark.req("RF-CM-01")
@pytest.mark.parametrize(
    "changes",
    [
        {"number": None},
        {"vat": ()},
        {"total": None},
        {"lines": (_line(price=None, amount=None),)},
    ],
    ids=["sin-numero", "sin-desglose", "sin-total", "linea-sin-importe"],
)
def test_una_factura_de_compra_lleva_lo_que_suma(changes: dict[str, object]) -> None:
    with pytest.raises(InvalidPurchaseError):
        _purchase(PurchaseKind.INVOICE, **changes)  # type: ignore[arg-type]


@pytest.mark.req("RF-CM-01")
def test_una_compra_tiene_lineas_y_un_desglose_sin_tipos_repetidos() -> None:
    with pytest.raises(InvalidPurchaseError):
        _purchase(lines=())
    with pytest.raises(InvalidPurchaseError):
        _purchase(vat=(_vat("60.00", "12.60"), _vat("60.00", "12.60")))
    with pytest.raises(InvalidPurchaseError):
        _purchase(approved=datetime(2026, 11, 20))  # noqa: DTZ001
    with pytest.raises(InvalidPurchaseError):
        _purchase(lines=(_line(" Cable"),))


# ----------------------------------------------------------------- total comprado


@pytest.mark.req("RN-16")
def test_solo_las_facturas_suman_y_el_abono_resta() -> None:
    invoice = _purchase()
    credit_note = _purchase(
        lines=(_line(price="-1.20", amount="-24.00", quantity="20"),),
        vat=(_vat("-24.00", "-5.04"),),
        total="-29.04",
        number="A-7",
    )
    note = _purchase(PurchaseKind.DELIVERY_NOTE)
    offer = _purchase(PurchaseKind.OFFER)

    totals = purchase_totals([invoice, note, credit_note, offer])

    assert (totals.base, totals.tax, totals.total) == (
        Money.of("96.00"),
        Money.of("20.16"),
        Money.of("116.16"),
    )
    assert totals.documents == (invoice.id, credit_note.id)


@pytest.mark.req("RN-16")
def test_la_retencion_no_resta_del_total_comprado() -> None:
    invoice = replace(_purchase(), withholding=Money.of("18.00"))
    assert purchase_totals([invoice]).total == Money.of("145.20")


@pytest.mark.req("RN-16")
def test_sin_facturas_el_total_es_cero_y_sin_documentos() -> None:
    totals = purchase_totals([_purchase(PurchaseKind.DELIVERY_NOTE)])
    assert (totals.total, totals.documents) == (Money.zero(), ())


_AMOUNTS = st.decimals(min_value=-5000, max_value=5000, places=2).map(Money)


@pytest.mark.req("RN-16")
@given(st.lists(st.tuples(st.sampled_from(PurchaseKind), _AMOUNTS, _AMOUNTS), max_size=8))
def test_el_total_es_la_suma_de_las_facturas_sean_del_signo_que_sean(
    rows: list[tuple[PurchaseKind, Money, Money]],
) -> None:
    documents = [
        _purchase(kind, vat=(PurchaseVatRow(rate=Percentage.of(21), base=base, tax=tax),))
        for kind, base, tax in rows
    ]
    totals = purchase_totals(documents)
    expected = sum(
        (base.amount + tax.amount for kind, base, tax in rows if kind is PurchaseKind.INVOICE),
        Decimal(0),
    )
    assert totals.total == Money(expected)


# ----------------------------------------------------------------- precio de coste


@pytest.mark.req("RF-CM-04")
@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (_line(price="1.20"), "1.20"),
        # Con el descuento de la línea aplicado.
        (_line(price="1.25", discount="10"), "1.125"),
        (_line(price="0.1234", amount="12.34", quantity="100"), "0.1234"),
        # Sin precio impreso, del importe y la cantidad, que ya son netos.
        (_line(price=None, amount="57.50", quantity="50"), "1.15"),
        (_line(price="-1.20", amount="-24.00", quantity="20"), "-1.20"),
        # Un albarán sin valorar no tiene precio.
        (_line(price=None, amount=None), None),
        (_line(price=None, amount="30.00", quantity=None), None),
    ],
)
def test_precio_unitario_neto(line: PurchaseLine, expected: str | None) -> None:
    price = net_unit_price(line)
    assert price == (None if expected is None else UnitPrice.of(expected))


@pytest.mark.req("RF-CM-04")
def test_clase_del_precio_de_coste_y_lineas_sin_precio() -> None:
    note = _purchase(
        PurchaseKind.DELIVERY_NOTE,
        lines=(_line(price=None, amount=None), _line("Tubo", unit="ud", price="3.00")),
        vat=(),
        total=None,
    )
    offer = _purchase(PurchaseKind.OFFER)

    (from_note,) = cost_prices_of(note)
    (from_offer,) = cost_prices_of(offer)

    # El albarán es «pagado» (RF-CM-04) aunque aún no se haya facturado.
    assert (from_note.kind, from_note.unit_price, from_note.line_position) == (
        CostPriceKind.PAID,
        UnitPrice.of("3.00"),
        1,
    )
    assert from_offer.kind is CostPriceKind.OFFER
    assert cost_prices_of(_purchase())[0].kind is CostPriceKind.PAID


def _price(
    supplier: SupplierId,
    price: str,
    issued: date,
    *,
    unit: str | None = "m",
    approved: datetime = APPROVED,
    kind: CostPriceKind = CostPriceKind.PAID,
) -> CostPrice:
    return CostPrice(
        supplier_id=supplier,
        unit=unit,
        unit_price=UnitPrice.of(price),
        kind=kind,
        issue_date=issued,
        approved_at=approved,
        purchase_document_id=PurchaseDocumentId(uuid4()),
        line_position=0,
    )


@pytest.mark.req("RF-CM-04")
def test_el_ultimo_de_cada_proveedor_y_unidad_sin_mediana() -> None:
    old = _price(SUPPLIER_A, "1.00", date(2026, 1, 10))
    expensive_but_last = _price(SUPPLIER_A, "9.99", date(2026, 11, 1), kind=CostPriceKind.OFFER)
    middle = _price(SUPPLIER_A, "1.10", date(2026, 6, 1))
    other_unit = _price(SUPPLIER_A, "120.00", date(2026, 3, 1), unit="rollo")
    other_supplier = _price(SUPPLIER_B, "1.05", date(2026, 10, 1))

    latest = latest_cost_prices([old, expensive_but_last, middle, other_unit, other_supplier])

    # Del más reciente al más antiguo; la oferta más cara manda por ser la última.
    assert latest == (expensive_but_last, other_supplier, other_unit)


@pytest.mark.req("RF-CM-04")
@pytest.mark.parametrize(
    ("kind", "refund"),
    [
        (PurchaseKind.INVOICE, _line(price="-1.20", amount="-24.00", quantity="20")),
        # El precio impreso en positivo y solo el importe restando.
        (PurchaseKind.INVOICE, _line(price="1.20", amount="-24.00", quantity="20")),
        (PurchaseKind.INVOICE, _line(price=None, amount="-24.00", quantity="20")),
        # Un albarán de devolución puede no llevar importe.
        (PurchaseKind.DELIVERY_NOTE, _line(price="-1.20", amount=None)),
    ],
    ids=["todo-negativo", "solo-el-importe", "sin-precio", "sin-importe"],
)
def test_un_abono_no_es_el_precio_de_coste(kind: PurchaseKind, refund: PurchaseLine) -> None:
    invoice = replace(_purchase(), issue_date=date(2026, 11, 1), lines=(_line(price="1.20"),))
    credit_note = replace(_purchase(kind), issue_date=date(2026, 11, 15), lines=(refund,))

    (latest,) = latest_cost_prices([*cost_prices_of(invoice), *cost_prices_of(credit_note)])

    assert (latest.unit_price, latest.issue_date) == (UnitPrice.of("1.20"), date(2026, 11, 1))


@pytest.mark.req("RF-CM-04")
def test_la_misma_unidad_escrita_de_otra_forma_es_el_mismo_precio() -> None:
    old = _price(SUPPLIER_A, "1.00", date(2026, 1, 10), unit="m")
    middle = _price(SUPPLIER_A, "1.10", date(2026, 6, 1), unit="ml")
    last = _price(SUPPLIER_A, "1.20", date(2026, 11, 1), unit="M.")
    without_unit = _price(SUPPLIER_A, "9.00", date(2026, 2, 1), unit=None)

    # Se conserva la unidad impresa; la que falta no se junta con ninguna.
    assert latest_cost_prices([old, last, middle, without_unit]) == (last, without_unit)


@pytest.mark.req("RF-CM-04")
def test_a_igual_fecha_manda_el_ultimo_confirmado() -> None:
    first = _price(SUPPLIER_A, "1.00", date(2026, 11, 1))
    later = _price(
        SUPPLIER_A, "1.30", date(2026, 11, 1), approved=datetime(2026, 11, 21, tzinfo=UTC)
    )
    assert latest_cost_prices([later, first]) == (later,)
    assert latest_cost_prices([first, later]) == (later,)


@pytest.mark.req("RF-CM-04")
@given(st.permutations(range(6)))
def test_el_resultado_no_depende_del_orden_de_llegada(order: list[int]) -> None:
    same_day = date(2026, 11, 1)
    prices = [
        _price(
            SUPPLIER_A if i % 2 else SUPPLIER_B, f"{i}.00", same_day, unit="m" if i < 4 else None
        )
        for i in range(6)
    ]
    assert latest_cost_prices([prices[i] for i in order]) == latest_cost_prices(prices)


@pytest.mark.req("RF-CM-04")
def test_sin_candidatos_no_hay_precio() -> None:
    assert latest_cost_prices([]) == ()
