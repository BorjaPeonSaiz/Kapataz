"""PdfRenderPort: el PDF de un presupuesto o una factura (RF-PR-06, RF-FA-07, ADR-010).

Declarado en la fase 2.0 del Bloque 7 para que la 2.4 (``ReportLabRenderer`` y
``FakePdfRender``) arranque con el contrato fijado; la 2.4 puede ajustarlo.

- **El adaptador no calcula nada.** Recibe un ``CommercialDocument`` con todos
  los importes ya calculados por el dominio (``quote_totals``, los totales de
  la factura; RN-02) y con los textos ya decididos. Solo maqueta.
- **Un mismo documento para presupuesto y factura:** el PDF de factura del
  Bloque 8 reutiliza el adaptador (plan maestro, Bloque 7). Lo que solo tiene
  uno de los dos va como opcional (la validez, el vencimiento, la retención).
- **Marcas:** ``is_draft`` pinta «BORRADOR» en la vista previa de un borrador
  (P4) y ``is_demo`` la marca «Documento de demostración» del espacio de
  demostración, también en los presupuestos (P9, RN-13).
- **Datos personales:** el documento lleva nombres, NIF y domicilios. Ningún
  ``repr`` los enseña y el adaptador no los registra (ADR-015).
"""

from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Protocol

from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.billing.tax import TaxRate


class CommercialDocumentKind(StrEnum):
    QUOTE = "quote"
    INVOICE = "invoice"
    CORRECTIVE_INVOICE = "corrective_invoice"


@dataclass(frozen=True, slots=True, kw_only=True)
class DocumentParty:
    """Emisor o destinatario impreso. En un presupuesto, el NIF y el domicilio pueden faltar."""

    name: str = field(repr=False)
    tax_id: str | None = field(default=None, repr=False)
    address: str | None = field(default=None, repr=False)
    trade_name: str | None = field(default=None, repr=False)
    phone: str | None = field(default=None, repr=False)
    email: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class DocumentLine:
    """Una línea impresa, con su importe ya calculado. El origen del precio no se imprime."""

    description: str = field(repr=False)
    quantity: Quantity
    unit: str | None
    unit_price: Money
    discount: Percentage | None
    amount: Money


@dataclass(frozen=True, slots=True, kw_only=True)
class DocumentTaxRow:
    """Una fila del desglose de IVA. ``rate`` None: inversión del sujeto pasivo."""

    rate: TaxRate | None
    base: Money
    tax: Money


@dataclass(frozen=True, slots=True, kw_only=True)
class CommercialDocument:
    """Lo que se imprime en el PDF de un presupuesto o una factura.

    ``tax_rows`` vacío y ``vat_pending`` en un borrador de presupuesto sin los
    datos del IVA de la obra: se imprime la base y el aviso, no un total.
    """

    kind: CommercialDocumentKind
    number: str
    issue_date: date
    issuer: DocumentParty
    recipient: DocumentParty
    lines: tuple[DocumentLine, ...]
    base: Money
    tax_rows: tuple[DocumentTaxRow, ...]
    total: Money | None
    version: int | None = None
    valid_until: date | None = None
    due_date: date | None = None
    subject: str | None = field(default=None, repr=False)
    withholding: Money | None = None
    amount_due: Money | None = None
    vat_pending: bool = False
    legal_mentions: tuple[str, ...] = ()
    conditions: str | None = field(default=None, repr=False)
    iban: str | None = field(default=None, repr=False)
    logo_png: bytes | None = field(default=None, repr=False)
    is_draft: bool = False
    is_demo: bool = False


class PdfRenderError(Exception):
    """No se ha podido generar el PDF. No lleva nada del documento."""


class PdfRenderPort(Protocol):
    """Genera el PDF de un documento comercial (``ReportLabRenderer``, ``FakePdfRender``)."""

    async def render(self, document: CommercialDocument) -> bytes:
        """El PDF en bytes. Lanza ``PdfRenderError`` si no se puede generar."""
        ...
