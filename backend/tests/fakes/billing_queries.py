"""Doble guionizado de ``BillingQueries`` para las pruebas unitarias de los casos de uso.

Las consultas agregadas (dos fuentes, rectificativas, RLS) se prueban contra
PostgreSQL en ``tests/integration/queries``. Aquí solo hace falta lo que
devuelve el puerto y con qué se le llamó, para probar lo que hace la
aplicación con ello: periodos, sumas netas, agrupación y límites.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Any
from uuid import UUID

from kapataz.application.ports.billing_queries import (
    CustomerMatch,
    DateRange,
    InvoicedDocument,
    InvoiceSource,
    InvoiceSummary,
    PriceSample,
    QuoteSummary,
    UnpaidInvoice,
)
from kapataz.application.ports.repositories import TenantNotSetError
from kapataz.domain.billing.quote import QuoteStatus
from kapataz.domain.customers.model import CustomerId


@dataclass
class ScriptedBillingQueries:
    customers: tuple[CustomerMatch, ...] = ()
    invoiced: tuple[InvoicedDocument, ...] = ()
    samples: tuple[PriceSample, ...] = ()
    # Lo que devuelve ``priced_lines``: todas las líneas, sin buscar un concepto.
    lines: tuple[PriceSample, ...] = ()
    invoices: tuple[InvoiceSummary, ...] = ()
    quotes: tuple[QuoteSummary, ...] = ()
    unpaid: tuple[UnpaidInvoice, ...] = ()
    printed_numbers: tuple[str, ...] = ()
    # (método, cuenta fijada, argumentos) de cada llamada.
    calls: list[tuple[str, UUID, dict[str, Any]]] = field(default_factory=list)
    _tenant: UUID | None = None

    def bind(self, tenant_id: UUID | None) -> None:
        self._tenant = tenant_id

    def _call(self, name: str, **arguments: Any) -> None:
        if self._tenant is None:
            msg = "Consulta sin cuenta fijada."
            raise TenantNotSetError(msg)
        self.calls.append((name, self._tenant, arguments))

    async def search_customers(self, text: str, *, limit: int) -> tuple[CustomerMatch, ...]:
        self._call("search_customers", text=text, limit=limit)
        return self.customers[:limit]

    async def invoiced_documents(
        self, *, period: DateRange, customer_id: CustomerId | None, limit: int
    ) -> tuple[InvoicedDocument, ...]:
        self._call("invoiced_documents", period=period, customer_id=customer_id, limit=limit)
        return self.invoiced[:limit]

    async def price_samples(
        self, concept: str, *, since: date | None = None, limit: int
    ) -> tuple[PriceSample, ...]:
        self._call("price_samples", concept=concept, since=since, limit=limit)
        return self.samples[:limit]

    async def priced_lines(self, *, since: date, limit: int) -> tuple[PriceSample, ...]:
        self._call("priced_lines", since=since, limit=limit)
        return self.lines[:limit]

    async def list_invoices(
        self,
        *,
        period: DateRange | None,
        customer_id: CustomerId | None,
        source: InvoiceSource | None,
        limit: int,
    ) -> tuple[InvoiceSummary, ...]:
        self._call(
            "list_invoices", period=period, customer_id=customer_id, source=source, limit=limit
        )
        return self.invoices[:limit]

    async def list_quotes(
        self,
        *,
        period: DateRange | None,
        customer_id: CustomerId | None,
        statuses: frozenset[QuoteStatus] | None,
        include_historical: bool,
        limit: int,
    ) -> tuple[QuoteSummary, ...]:
        self._call(
            "list_quotes",
            period=period,
            customer_id=customer_id,
            statuses=statuses,
            include_historical=include_historical,
            limit=limit,
        )
        return self.quotes[:limit]

    async def unpaid_invoices(
        self, *, customer_id: CustomerId | None, limit: int, today: date
    ) -> tuple[UnpaidInvoice, ...]:
        self._call("unpaid_invoices", customer_id=customer_id, limit=limit, today=today)
        return self.unpaid[:limit]

    async def printed_invoice_numbers(self, year: int) -> tuple[str, ...]:
        self._call("printed_invoice_numbers", year=year)
        return self.printed_numbers
