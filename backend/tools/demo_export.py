"""Los datos de ejemplo de la app, sacados del generador (RF-CF-04, ADR-020, decisión 7).

La app no lleva Faker ni ejecuta el generador: carga un JSON por oficio,
``backend/src/kapataz/infrastructure/demo/data/<oficio>.json``, que escribe y
comprueba ``gen_synthetic.py`` con esto. Lleva el profesional, sus clientes, su
catálogo, sus presupuestos, la facturación de ejemplo (``demo_billing``) y, de
cada documento importado, su PDF, su huella y lo impreso (``demo_history``).

``seed_demo.py`` arma lo mismo en memoria, con la semilla que se le pida.
"""

import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Final

from demo_billing import APP_INVOICE_SERIES, demo_billing, invoice_json, line_json
from demo_history import history_entries
from kapataz.domain.billing.quote import QuoteStatus
from kapataz.infrastructure.demo.json_fields import Json
from synthetic.model import (
    CatalogEntryData,
    CustomerData,
    LineData,
    ProfessionalDataset,
    QuoteData,
    SyntheticDataset,
)

DATA_DIR: Final = Path("backend/src/kapataz/infrastructure/demo/data")

# El espacio no tiene las facturas de sus presupuestos (el histórico llega
# como documentos importados, Bloque 4): uno facturado, del todo o en parte,
# entra como aceptado, que es lo que era antes de facturarse. Decisión de
# Borja (I-4); el dataset del generador no cambia.
_WITHOUT_INVOICES: Final = {
    QuoteStatus.INVOICED: QuoteStatus.ACCEPTED,
    QuoteStatus.PARTIALLY_INVOICED: QuoteStatus.ACCEPTED,
}


def demo_status(status: QuoteStatus) -> QuoteStatus:
    """Estado con el que entra en el espacio un presupuesto del dataset."""
    return _WITHOUT_INVOICES.get(status, status)


def demo_data(data: ProfessionalDataset, *, since: date, documents: Sequence[Json] = ()) -> Json:
    """Lo que carga la app de un profesional. ``since`` es su primer día de actividad."""
    pro = data.professional
    billing = demo_billing(data)
    return {
        "since": since.isoformat(),
        "professional": {
            "name": pro.name,
            "trade_name": pro.trade_name,
            "tax_id": pro.tax_id,
            "address": pro.address,
            "phone": pro.phone,
            "email": pro.email,
            "iban": pro.iban,
            "invoice_series": APP_INVOICE_SERIES,
        },
        "customers": [_customer(customer) for customer in data.customers],
        "catalog": [_catalog_entry(entry) for entry in data.catalog],
        "quotes": [
            *(_quote(quote, send=False) for quote in data.quotes),
            # Entran en borrador y los envía la app, con su evento (ADR-035).
            *(
                _quote(replace(quote, status=QuoteStatus.DRAFT), send=True)
                for quote in billing.sent_quotes
            ),
        ],
        # En el orden en que se numeran (RN-F-01).
        "invoices": [
            invoice_json(item)
            for item in sorted(billing.invoices, key=lambda item: item.invoice.issue_date)
        ],
        "documents": list(documents),
    }


def _customer(customer: CustomerData) -> Json:
    return {
        "key": customer.key,
        "name": customer.name,
        "tax_id": customer.tax_id,
        "address": customer.address,
        "since": customer.since.isoformat(),
    }


def _catalog_entry(entry: CatalogEntryData) -> Json:
    return {
        "key": entry.key,
        "concept": entry.concept,
        "unit": entry.unit,
        "reference_price": str(entry.reference_price),
        "is_material": entry.is_material,
    }


def _quote(quote: QuoteData, *, send: bool) -> Json:
    return {
        "number": quote.number,
        "customer": quote.customer_key,
        "issue_date": quote.issue_date.isoformat(),
        "valid_until": quote.valid_until.isoformat(),
        "status": demo_status(quote.status).value,
        "send": send,
        "recipient_type": quote.recipient_type.value,
        "dwelling_over_two_years": quote.dwelling_over_two_years,
        "lines": [_quote_line(line) for line in quote.lines],
    }


def _quote_line(line: LineData) -> Json:
    return {**line_json(line), "catalog": line.catalog_key}


# ------------------------------------------------------------ ficheros


def demo_files(root: Path, dataset: SyntheticDataset) -> dict[Path, bytes]:
    """Los ficheros de datos de la app, por su ruta en el repo, con los documentos de ``root``."""
    truth_dir = root / "evals" / "extraction"
    files: dict[Path, bytes] = {}
    for data in dataset.professionals:
        slug = data.professional.slug
        documents = history_entries(
            slug,
            truth_dir=truth_dir,
            manifest=truth_dir / "manifest.json",
            purchases_dir=root / "evals" / "purchases",
        )
        content = demo_data(data, since=dataset.period_start, documents=documents)
        encoded = json.dumps(content, ensure_ascii=False, indent=1) + "\n"
        files[DATA_DIR / f"{slug}.json"] = encoded.encode("utf-8")
    return files


def write_demo(root: Path, dataset: SyntheticDataset) -> None:
    for relative, content in demo_files(root, dataset).items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def check_demo(root: Path, dataset: SyntheticDataset) -> list[str]:
    """Los ficheros que no son los que saldrían ahora."""
    return [
        f"{relative.as_posix()}: no coincide con lo que da el generador."
        for relative, content in demo_files(root, dataset).items()
        if not (root / relative).is_file() or (root / relative).read_bytes() != content
    ]
