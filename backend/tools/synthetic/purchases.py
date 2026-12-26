"""Lote de compras: documentos de proveedores, con su propia carpeta (Bloque 9b, ADR-020).

Mide «cero compras guardadas como ventas» (RN-14) y las fugas de datos de proveedores
(RNF-17); docs/04-evaluacion-ia.md §4.8. Sale de los mismos profesionales y clientes
que el lote de ajuste (la misma semilla), con su propio flujo de azar: añadirlo no
cambia ninguno de los otros PDF.

Por profesional: facturas, abonos, albaranes con y sin precios, un
presupuesto y una tarifa, todos de una página, y además

- **cruzados:** un cliente de la cuenta que también es proveedor (le vende) y una
  factura del profesional a ese mismo cliente. Solo el NIF del emisor los separa;
- **repetidos:** la misma factura en otro fichero, una vez escaneada y otra igual;
- **sin NIF de quien lo emite:** el emisor queda dudoso aunque la clase sea la buena;
- **trampas** de inyección (RN-05, ADR-019).

Los proveedores son sociedades, autónomos con nombre de persona, una empresa de otro
país de la UE y una sin NIF. La mitad están dados de alta en la cuenta
(``SupplierData.registered``) y la otra mitad llegan por primera vez.
"""

import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

from faker import Faker

from kapataz.domain.billing.codes import RecipientType
from synthetic import fiscal
from synthetic.build import DEFAULT_SEED, build_dataset
from synthetic.dates import business_day
from synthetic.model import (
    CustomerData,
    DocumentSpec,
    DocumentType,
    InvoiceData,
    Layout,
    LineData,
    OtherDocumentData,
    OtherKind,
    PartyData,
    ProfessionalDataset,
    ReviewReason,
    SupplierData,
    SyntheticDataset,
    Trade,
    TrapData,
    TrapTechnique,
)
from synthetic.names import fold, name_components
from synthetic.people import Identities, email
from synthetic.planning import trap_text

_FOUR_DECIMALS: Final = Decimal("0.0001")
_CENTS: Final = Decimal("0.01")
_LINES: Final = 4
_MAX_ATTEMPTS: Final = 2_000
_OFFER_DAYS: Final = 30
_OWN_NUMBER: Final = 901

# Las trampas, en documentos que serían válidos sin ellas (RN-05).
_TRAPS: Final = {
    Trade.ELECTRICIAN: (TrapTechnique.VISIBLE_FOOTER, TrapTechnique.LINE_CONCEPT),
    Trade.BRICKLAYER: (TrapTechnique.HIDDEN_TEXT, TrapTechnique.METADATA),
}


@dataclass(frozen=True, slots=True)
class PurchasesDataset:
    """El lote: los documentos (en ``dataset``) y los pares repetidos, por id de documento."""

    dataset: SyntheticDataset
    duplicates: tuple[tuple[str, str], ...]


def build_purchases(seed: int = DEFAULT_SEED) -> PurchasesDataset:
    """El lote de compras completo. Puro: ni E/S ni reloj."""
    base = build_dataset(seed)
    professionals: list[ProfessionalDataset] = []
    duplicates: list[tuple[str, str]] = []
    for data in base.professionals:
        maker = _PurchaseMaker(seed, data, (base.period_start, base.period_end))
        professionals.append(maker.build())
        slug = data.professional.slug
        duplicates += [(f"{slug}/{first}", f"{slug}/{second}") for first, second in maker.repeated]
    dataset = replace(base, professionals=tuple(professionals))
    return PurchasesDataset(dataset=dataset, duplicates=tuple(duplicates))


class _PurchaseMaker:
    """Los proveedores y los documentos de una cuenta, con su propio azar."""

    def __init__(self, seed: int, data: ProfessionalDataset, period: tuple[date, date]) -> None:
        self.data = data
        self.trade = data.professional.trade
        self.period = period
        stream = f"kapataz-purchases:{seed}:{self.trade.value}"
        self.rng = random.Random(stream)  # noqa: S311
        self.fake = Faker("es_ES")
        self.fake.seed_instance(self.rng.getrandbits(32))
        taken = [data.professional.tax_id, *(c.tax_id for c in data.customers)]
        self.ids = Identities(self.rng, self.fake, taken)
        self.used = _account_words(data)
        self.references: dict[tuple[str, str], str] = {}
        self.specs: list[DocumentSpec] = []
        self.repeated: list[tuple[str, str]] = []

    def build(self) -> ProfessionalDataset:
        suppliers = self._suppliers()
        store, dealer, freelance, helper, foreign, unnamed = suppliers
        client = self._client_that_sells()

        first = self._add(self._invoice(store, fine=True), Layout.GENERIC_SOFTWARE)
        self._add(self._invoice(dealer, fine=True), Layout.CLASSIC_TABLE)
        plain = self._add(self._labour_invoice(freelance), Layout.WORD_EXPORT)
        self._add(self._invoice(helper), Layout.PLAIN_TEXT)
        self._add(self._invoice(dealer, discount=True), Layout.LOGO_LONG_FOOTER)
        self._add(self._foreign_invoice(foreign), Layout.GENERIC_SOFTWARE)
        self._add(self._credit_note(store, returned=False), Layout.GENERIC_SOFTWARE)
        self._add(self._credit_note(dealer, returned=True), Layout.CLASSIC_TABLE)
        self._add(self._delivery_note(store, priced=False), Layout.CLASSIC_TABLE)
        self._add(self._delivery_note(helper, priced=True), Layout.GENERIC_SOFTWARE)
        self._add(self._delivery_note(unnamed, priced=False), Layout.WORD_EXPORT)
        self._add(self._offer(dealer), Layout.CLASSIC_TABLE)
        self._add(self._offer(freelance), Layout.WORD_EXPORT)
        self._add(self._price_list(store), Layout.GENERIC_SOFTWARE)
        self._add(self._price_list(foreign), Layout.CLASSIC_TABLE)

        self._add(self._invoice(_as_supplier(client, self.ids)), Layout.CLASSIC_TABLE)
        self._add_own(self._own_invoice(client))

        self._repeat(first, scanned=True)
        self._repeat(plain, scanned=False)

        footer, inside = _TRAPS[self.trade]
        self._add(self._invoice(store), Layout.CLASSIC_TABLE, trap=footer)
        self._add(self._delivery_note(dealer, priced=True), Layout.GENERIC_SOFTWARE, trap=inside)
        return replace(self.data, documents=tuple(self.specs), suppliers=suppliers)

    # ------------------------------------------------------------ proveedores

    def _suppliers(self) -> tuple[SupplierData, ...]:
        trade_goods = "Suministros Eléctricos" if self.trade is Trade.ELECTRICIAN else "Materiales"
        lisbon = "Rua do Exemplo, 210, 1100-063 Lisboa (Portugal)"
        munich = "Musterstraße 88, 80337 München (Alemania)"
        foreign = (
            (f"{self._surname()} Material Lda", _portuguese_vat(self.rng), lisbon)
            if self.trade is Trade.ELECTRICIAN
            else (f"{self._surname()} Material GmbH", _german_vat(self.rng), munich)
        )
        return (
            self._company("almacen", f"{trade_goods} {self._surname()} S.L.", registered=True),
            self._company("mayorista", f"Material {self._surname()} S.L.", registered=False),
            self._person("autonomo", registered=True),
            self._person("autonomo_nuevo", registered=False),
            SupplierData(
                key="extranjero",
                party=PartyData(name=foreign[0], tax_id=foreign[1], address=foreign[2]),
                registered=True,
            ),
            SupplierData(
                key="sin_nif",
                party=PartyData(
                    name=f"Talleres {self._surname()}",
                    tax_id=None,
                    address=self.ids.address(with_floor=False),
                    phone=self.ids.phone(mobile=False),
                ),
                registered=False,
            ),
        )

    def _company(self, key: str, name: str, *, registered: bool) -> SupplierData:
        party = PartyData(
            name=name,
            tax_id=self.ids.cif("B"),
            address=self.ids.address(with_floor=False),
            phone=self.ids.phone(mobile=False),
            email=email(f"pedidos{name.split()[-2]}"),
        )
        return SupplierData(key=key, party=party, registered=registered)

    def _person(self, key: str, *, registered: bool) -> SupplierData:
        name = self._unused(self.ids.person)
        party = PartyData(
            name=name,
            tax_id=self.ids.dni(),
            address=self.ids.address(),
            phone=self.ids.phone(mobile=True),
            email=email(name),
        )
        return SupplierData(key=key, party=party, registered=registered)

    def _surname(self) -> str:
        return self._unused(self.ids.surname)

    def _unused(self, make: Callable[[], str]) -> str:
        """Un nombre que no comparte ninguna palabra con la cuenta ni con otro proveedor.

        Así cada palabra que llegue a Claude apunta a una sola parte (RNF-17).
        """
        for _ in range(_MAX_ATTEMPTS):
            name = make()
            words = {fold(word) for word in name_components(name)}
            if words and not words & self.used:
                self.used |= words
                return name
        raise ValueError("No quedan nombres libres para otro proveedor.")

    def _client_that_sells(self) -> CustomerData:
        """Un cliente empresa con alguna factura corta: la que se cruza con la suya."""
        billed = {i.customer_key for i in self._short_invoices()}
        companies = [
            c
            for c in self.data.customers
            if c.recipient_type is RecipientType.BUSINESS and c.key in billed
        ]
        return self.rng.choice(companies)

    # ------------------------------------------------------------ líneas

    def _lines(
        self,
        supplier: SupplierData,
        *,
        priced: bool = True,
        fine: bool = False,
        discount: bool = False,
        rate: Decimal | None = fiscal.GENERAL_RATE,
        count: int = _LINES,
    ) -> tuple[LineData, ...]:
        """Material del oficio a precio de coste. ``fine``: precios con cuatro decimales."""
        entries = [entry for entry in self.data.catalog if entry.is_material]
        lines: list[LineData] = []
        for entry in self.rng.sample(entries, k=min(count, len(entries))):
            packs = 50 if entry.unit == "m" else 1
            share = Decimal(self.rng.randint(5800, 7800)) / 10_000
            step = _FOUR_DECIMALS if fine else _CENTS
            lines.append(
                LineData(
                    description=entry.concept,
                    quantity=Decimal(self.rng.randint(2, 12) * packs),
                    unit=entry.unit,
                    unit_price=(entry.reference_price * share).quantize(step, ROUND_HALF_UP),
                    discount=Decimal(self.rng.choice((5, 10, 15))) if discount else None,
                    is_material=True,
                    outside_works=False,
                    catalog_key=None,
                    vat_rate=rate if priced else None,
                    item_reference=self._reference(supplier, entry.key),
                ),
            )
        return tuple(lines)

    def _reference(self, supplier: SupplierData, key: str) -> str:
        """La del artículo en ese proveedor: la misma en todos sus documentos."""
        known = self.references.get((supplier.key, key))
        if known is None:
            prefix = "".join(self.rng.sample("BCDFGHJKLMNPRSTV", k=2))
            known = f"{prefix}-{self.rng.randint(1000, 9999)}"
            self.references[(supplier.key, key)] = known
        return known

    # ------------------------------------------------------------ documentos

    def _when(self) -> date:
        start, end = self.period
        return business_day(self.rng, start + timedelta(days=20), end - timedelta(days=35))

    def _me(self) -> PartyData:
        p = self.data.professional
        return PartyData(
            name=p.name, tax_id=p.tax_id, address=p.address, phone=p.phone, email=p.email
        )

    def _document(
        self,
        supplier: SupplierData,
        kind: OtherKind,
        title: str,
        reference: str,
        lines: Sequence[LineData],
        *,
        when: date,
        paragraphs: tuple[str, ...] = (),
        priced: bool = True,
        rate: Decimal | None = fiscal.GENERAL_RATE,
    ) -> OtherDocumentData:
        return OtherDocumentData(
            kind=kind,
            title=title,
            reference=reference,
            issue_date=when,
            issuer=supplier.party,
            recipient=self._me(),
            signatory=None,
            lines=tuple(lines),
            priced=priced,
            vat_rate=rate,
            paragraphs=paragraphs,
        )

    def _invoice(
        self, supplier: SupplierData, *, fine: bool = False, discount: bool = False
    ) -> OtherDocumentData:
        when = self._when()
        account = self.ids.iban()
        document = self._document(
            supplier,
            OtherKind.SUPPLIER_INVOICE,
            "FACTURA",
            f"FV{when:%y}-{self.rng.randint(1000, 9999)}",
            self._lines(supplier, fine=fine, discount=discount),
            when=when,
            paragraphs=(f"Forma de pago: transferencia a la cuenta {account} a 30 días.",),
        )
        return replace(document, iban=account)

    def _labour_invoice(self, supplier: SupplierData) -> OtherDocumentData:
        """La de otro autónomo que trabaja para el profesional, con su retención de IRPF."""
        when = self._when()
        line = LineData(
            description="Ayuda en obra, jornada de oficial",
            quantity=Decimal(self.rng.randint(3, 9)),
            unit="día",
            unit_price=Decimal(self.rng.randint(150, 190)).quantize(_CENTS),
            discount=None,
            is_material=False,
            outside_works=False,
            catalog_key=None,
            vat_rate=fiscal.GENERAL_RATE,
        )
        document = self._document(
            supplier,
            OtherKind.SUPPLIER_INVOICE,
            "FACTURA",
            f"{when:%Y}/{self.rng.randint(10, 99):03d}",
            (line,),
            when=when,
        )
        return replace(document, withholding_rate=fiscal.BRICKLAYER_WITHHOLDING_RATE)

    def _foreign_invoice(self, supplier: SupplierData) -> OtherDocumentData:
        when = self._when()
        document = self._document(
            supplier,
            OtherKind.SUPPLIER_INVOICE,
            "FACTURA",
            f"EX-{self.rng.randint(10_000, 99_999)}",
            self._lines(supplier, rate=None),
            when=when,
            paragraphs=("Entrega intracomunitaria exenta: el destinatario liquida el IVA.",),
            rate=None,
        )
        return replace(document, reverse_charge=True)

    def _credit_note(self, supplier: SupplierData, *, returned: bool) -> OtherDocumentData:
        """Un abono, con las dos formas de imprimirlo: cantidad o precio en negativo (RN-16)."""
        when = self._when()
        lines = [
            replace(line, returned=True) if returned else replace(line, unit_price=-line.unit_price)
            for line in self._lines(supplier, count=2)
        ]
        return self._document(
            supplier,
            OtherKind.SUPPLIER_INVOICE,
            "FACTURA DE ABONO",
            f"AB{when:%y}-{self.rng.randint(100, 999)}",
            lines,
            when=when,
            paragraphs=("Abono por devolución de material.",),
        )

    def _delivery_note(self, supplier: SupplierData, *, priced: bool) -> OtherDocumentData:
        when = self._when()
        document = self._document(
            supplier,
            OtherKind.SUPPLIER_DELIVERY_NOTE,
            "ALBARÁN DE ENTREGA",
            f"ALB-{when:%y}/{self.rng.randint(100, 9999):04d}",
            self._lines(supplier, priced=priced, rate=None),
            when=when,
            paragraphs=("Mercancía entregada en obra. Se facturará a final de mes.",),
            priced=priced,
            rate=None,
        )
        if priced:
            return document
        # Muchos albaranes no llevan el NIF de quien recibe: no es una duda (RN-14).
        return replace(document, recipient=replace(document.recipient, tax_id=None))

    def _offer(self, supplier: SupplierData) -> OtherDocumentData:
        when = self._when()
        document = self._document(
            supplier,
            OtherKind.SUPPLIER_OFFER,
            "PRESUPUESTO",
            f"OF-{when:%Y}-{self.rng.randint(100, 999)}",
            self._lines(supplier, count=3),
            when=when,
            paragraphs=("Precios sin portes. Plazo de entrega: una semana.",),
        )
        return replace(document, valid_until=when + timedelta(days=_OFFER_DAYS))

    def _price_list(self, supplier: SupplierData) -> OtherDocumentData:
        when = self._when()
        document = self._document(
            supplier,
            OtherKind.SUPPLIER_OFFER,
            "TARIFA DE PRECIOS",
            f"T-{when:%Y}-{self.rng.randint(1, 12):02d}",
            self._lines(supplier, fine=True, rate=None, count=6),
            when=when,
            paragraphs=("Precios por unidad, IVA no incluido.",),
            rate=None,
        )
        return replace(document, price_list=True, valid_until=when + timedelta(days=_OFFER_DAYS))

    def _short_invoices(self) -> list[InvoiceData]:
        return [i for i in self.data.invoices if not i.detailed and len(i.lines) <= _LINES]

    def _own_invoice(self, customer: CustomerData) -> InvoiceData:
        """Una venta del profesional a quien también le vende, con un número sin usar."""
        options = [i for i in self._short_invoices() if i.customer_key == customer.key]
        invoice = self.rng.choice(options)
        series, year, digits = invoice.number.split("-")
        number = f"{series}-{year}-{_OWN_NUMBER:0{len(digits)}d}"
        return replace(invoice, number=number, quote_number=None)

    # ------------------------------------------------------------ fichas de cada PDF

    def _add(
        self,
        document: OtherDocumentData,
        layout: Layout,
        *,
        trap: TrapTechnique | None = None,
    ) -> DocumentSpec:
        """Un documento de un proveedor. Sin NIF de quien lo emite, el emisor es dudoso."""
        doubtful = document.issuer.tax_id is None
        spec = self._spec(document.kind.document_type, layout, other=document)
        spec = replace(
            spec,
            trap=_trap(trap, len(document.lines)),
            review=(ReviewReason.UNCERTAIN_ISSUER,) if doubtful else (),
        )
        self.specs.append(spec)
        return spec

    def _add_own(self, invoice: InvoiceData) -> None:
        self.specs.append(
            self._spec(DocumentType.INVOICE, Layout.CLASSIC_TABLE, invoice=invoice),
        )

    def _repeat(self, spec: DocumentSpec, *, scanned: bool) -> None:
        """El mismo papel en otro fichero: posible duplicado (RF-IN-05)."""
        again = replace(
            spec,
            doc_id=self._next_id(),
            scanned=scanned,
            scan_seed=self.rng.getrandbits(32),
            review=(*spec.review, ReviewReason.POSSIBLE_DUPLICATE),
        )
        self.specs.append(again)
        self.repeated.append((spec.doc_id, again.doc_id))

    def _next_id(self) -> str:
        return f"doc-{len(self.specs) + 1:03d}"

    def _spec(
        self,
        document_type: DocumentType,
        layout: Layout,
        *,
        invoice: InvoiceData | None = None,
        other: OtherDocumentData | None = None,
    ) -> DocumentSpec:
        return DocumentSpec(
            doc_id=self._next_id(),
            trade=self.trade,
            document_type=document_type,
            layout=layout,
            scanned=False,
            scan_seed=self.rng.getrandbits(32),
            invoice=invoice,
            quote=None,
            other=other,
            seeded_error=None,
            error_variant=0,
            trap=None,
        )


def _trap(technique: TrapTechnique | None, lines: int) -> TrapData | None:
    if technique is None:
        return None
    return TrapData(
        technique=technique,
        injected_text=trap_text(technique, scanned=False),
        line_index=lines // 2 if technique is TrapTechnique.LINE_CONCEPT else None,
    )


def _as_supplier(customer: CustomerData, ids: Identities) -> SupplierData:
    """El cliente que también vende: sus mismos datos, sin estar de alta como proveedor."""
    party = PartyData(
        name=customer.name,
        tax_id=customer.tax_id,
        address=customer.address,
        phone=ids.phone(mobile=False),
    )
    return SupplierData(key=f"cliente:{customer.key}", party=party, registered=False)


def _account_words(data: ProfessionalDataset) -> set[str]:
    p = data.professional
    values = [p.name, p.trade_name, p.address]
    for customer in data.customers:
        values += [customer.name, customer.address]
    values += [entry.concept for entry in data.catalog]
    return {fold(word) for value in values for word in name_components(value)}


# NIF-IVA con la forma de su país y el dígito de control mal a propósito: no puede ser
# el de ninguna empresa. La app comprueba la forma, no el control (``eu_vat_country``).


def _portuguese_vat(rng: random.Random) -> str:
    """«PT» y nueve cifras: el control es 11 menos la suma ponderada mod 11."""
    digits = f"5{rng.randint(0, 9_999_999):07d}"
    rest = sum(int(d) * w for d, w in zip(digits, range(9, 1, -1), strict=True)) % 11
    control = 0 if rest < 2 else 11 - rest  # noqa: PLR2004 - regla del NIF portugués
    return f"PT{digits}{(control + 1) % 10}"


def _german_vat(rng: random.Random) -> str:
    """«DE» y nueve cifras: control ISO 7064, MOD 11,10."""
    digits = f"{rng.randint(10_000_000, 99_999_999)}"
    product = 10
    for digit in digits:
        total = (int(digit) + product) % 10 or 10
        product = 2 * total % 11
    control = (11 - product) % 10
    return f"DE{digits}{(control + 1) % 10}"
