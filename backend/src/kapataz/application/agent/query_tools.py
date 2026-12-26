"""Ejecutores de las herramientas de consulta sobre la facturación (RF-CO-01 a RF-CO-06).

Cada ejecutor traduce los parámetros ya validados del modelo (``tool_specs``)
a su caso de uso de ``application/use_cases/queries`` y el resultado a un
``ToolOutput``. No calcula nada: los importes son los que devuelve el caso de
uso (RN-02), y van como ``Money`` para que el orquestador los convierta en
marcadores. Las entidades van como ``EntityRef`` (referencias cortas) y el
texto que puede venir de un documento importado (nombres de clientes,
números impresos, conceptos), como ``UntrustedText``.

La cuenta es siempre la de la sesión (``ToolContext.tenant_id``) y el cliente,
el id real que resolvió el orquestador desde una referencia del turno
(``ToolContext.resolved``), nunca un id que escriba el modelo.

- Un periodo con solo una fecha queda abierto por el otro lado.
- Un cliente que ya no existe vuelve al modelo como error, sin más datos.
- **Contenido sospechoso** (S6-06, ADR-019): cada resultado se marca como
  sospechoso si cita un documento del histórico con contenido sospechoso o
  un cliente que aparece en uno (``SuspiciousSourcesPort``), igual que los
  de ``buscar_trabajos_similares`` (S5-07). El orquestador deja entonces la
  conversación sin escrituras.
- **Consultas acotadas** (S6-14): si el periodo tiene demasiados documentos
  para sumarlos o la consulta pasa de su tiempo en la base de datos, el modelo
  recibe qué hacer (acotar el periodo o el cliente), no el error genérico.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Final
from uuid import UUID

from kapataz.application.agent.executors import ToolContext, ToolExecutor
from kapataz.application.agent.references import DocumentType, EntityInfo, EntityRef, RefKind
from kapataz.application.agent.results import (
    ToolExecutionError,
    ToolOutput,
    ToolValue,
    UntrustedText,
)
from kapataz.application.agent.tool_messages import (
    CUSTOMER_NOT_FOUND,
    FEW_SAMPLES,
    SUPPLIER_NOT_FOUND,
)
from kapataz.application.agent.tool_specs import (
    CustomerRankingArgs,
    ListInvoicesArgs,
    ListQuotesArgs,
    OutstandingPaymentsArgs,
    SearchCustomersArgs,
    ToolArguments,
    TotalInvoicedArgs,
    UsualPriceArgs,
)
from kapataz.application.ports.billing_queries import (
    BillingQueryTimeoutError,
    DateRange,
    InvoiceSource,
    SourceKind,
    SourceRef,
)
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.suspicious_sources import SuspiciousSourcesPort
from kapataz.application.use_cases.documents.common import SupplierNotFoundError
from kapataz.application.use_cases.queries.common import (
    CustomerNotFoundError,
    InvoicedGrouping,
    TooManyDocumentsError,
)
from kapataz.application.use_cases.queries.list_invoices import InvoiceFilters, ListInvoices
from kapataz.application.use_cases.queries.list_quotes import (
    PENDING_RESPONSE,
    ListQuotes,
    QuoteFilters,
)
from kapataz.application.use_cases.queries.outstanding_payments import ListOutstandingPayments
from kapataz.application.use_cases.queries.rank_customers import RankCustomers
from kapataz.application.use_cases.queries.search_customers import SearchCustomers
from kapataz.application.use_cases.queries.total_invoiced import (
    InvoicedBreakdown,
    InvoicedSource,
    TotalInvoiced,
)
from kapataz.application.use_cases.queries.usual_price import GetUsualPrice
from kapataz.domain.assistant.tools import ToolName
from kapataz.domain.billing.invoiced import InvoicedAmounts
from kapataz.domain.billing.quote import QuoteStatus
from kapataz.domain.clock import Clock
from kapataz.domain.customers.model import CustomerId

# Un periodo abierto por un lado (solo «desde» o solo «hasta»).
OPEN_START: Final = date(1900, 1, 1)
OPEN_END: Final = date(9999, 12, 31)

NO_CUSTOMERS: Final = "Ningún cliente se llama así."
NO_PRICE: Final = "No hay ninguna línea facturada de ese concepto."
TOO_MANY_DOCUMENTS: Final = (
    "Hay demasiados documentos en ese periodo para sumarlos de una vez: "
    "acota el periodo (por años), el cliente o el proveedor."
)
QUERY_TIMEOUT: Final = "La consulta ha tardado demasiado; prueba con un periodo más corto."

_REF_KINDS: Final = {
    SourceKind.ISSUED_INVOICE: RefKind.INVOICE,
    SourceKind.QUOTE: RefKind.QUOTE,
    SourceKind.HISTORICAL_INVOICE: RefKind.DOCUMENT,
    SourceKind.HISTORICAL_QUOTE: RefKind.DOCUMENT,
}
_HISTORICAL: Final = frozenset({SourceKind.HISTORICAL_INVOICE, SourceKind.HISTORICAL_QUOTE})
_DOCUMENT_TYPES: Final = {
    SourceKind.ISSUED_INVOICE: DocumentType.INVOICE,
    SourceKind.QUOTE: DocumentType.QUOTE,
    SourceKind.HISTORICAL_INVOICE: DocumentType.INVOICE,
    SourceKind.HISTORICAL_QUOTE: DocumentType.QUOTE,
}
_SOURCES: Final = {"emitidas": InvoiceSource.ISSUED, "historico": InvoiceSource.HISTORICAL}
_QUOTE_STATES: Final[Mapping[str, frozenset[QuoteStatus]]] = {
    "pendientes_de_respuesta": PENDING_RESPONSE,
    "aceptados": frozenset(
        {QuoteStatus.ACCEPTED, QuoteStatus.PARTIALLY_INVOICED, QuoteStatus.INVOICED}
    ),
    "rechazados": frozenset({QuoteStatus.REJECTED}),
    "borradores": frozenset({QuoteStatus.DRAFT}),
}


class SearchCustomersExecutor:
    def __init__(self, use_case: SearchCustomers) -> None:
        self._use_case = use_case

    async def execute(self, context: ToolContext, arguments: ToolArguments) -> ToolOutput:
        args = expect_arguments(arguments, SearchCustomersArgs)
        result = await self._use_case.execute(context.tenant_id, args.texto)
        if not result.matches:
            return ToolOutput({"resultado": NO_CUSTOMERS, "clientes": []})
        return ToolOutput(
            {
                "clientes": [
                    {
                        "cliente": _customer(match.id, match.name),
                        "nombre": UntrustedText(match.name),
                    }
                    for match in result.matches
                ]
            },
            row_count=len(result.matches),
        )


class TotalInvoicedExecutor:
    def __init__(self, use_case: TotalInvoiced) -> None:
        self._use_case = use_case

    async def execute(self, context: ToolContext, arguments: ToolArguments) -> ToolOutput:
        args = expect_arguments(arguments, TotalInvoicedArgs)
        customer_id = _resolved_customer(context)
        result = await self._use_case.execute(
            context.tenant_id,
            period=DateRange(args.desde, args.hasta),
            customer_id=customer_id,
            group_by=None if args.agrupar_por is None else InvoicedGrouping(args.agrupar_por),
        )
        data: dict[str, ToolValue] = {
            "periodo": period_value(result.period),
            "facturado": _breakdown(result.amounts),
        }
        if result.customer_id is not None:
            data["cliente"] = _customer(result.customer_id)
        if result.groups:
            data["desglose"] = [
                {
                    **({"periodo": period_value(group.period)} if group.period is not None else {}),
                    **(
                        {
                            "cliente": _customer(group.customer_id, group.customer_name),
                            "nombre": UntrustedText(group.customer_name or ""),
                        }
                        if group.customer_id is not None
                        else {}
                    ),
                    "facturado": _breakdown(group.amounts),
                }
                for group in result.groups
            ]
        data["documentos"] = [_invoiced_source(source) for source in result.sources]
        data["hay_mas_documentos"] = result.sources_truncated
        return ToolOutput(
            data, row_count=len(result.sources), sources_truncated=result.sources_truncated
        )


class CustomerRankingExecutor:
    def __init__(self, use_case: RankCustomers) -> None:
        self._use_case = use_case

    async def execute(self, context: ToolContext, arguments: ToolArguments) -> ToolOutput:
        args = expect_arguments(arguments, CustomerRankingArgs)
        result = await self._use_case.execute(
            context.tenant_id, period=DateRange(args.desde, args.hasta), limit=args.limite
        )
        return ToolOutput(
            {
                "periodo": period_value(result.period),
                "clientes_con_facturacion": result.customer_count,
                "ranking": [
                    {
                        "posicion": item.position,
                        "cliente": _customer(item.customer_id, item.customer_name),
                        "nombre": UntrustedText(item.customer_name),
                        "facturado": _breakdown(item.amounts),
                        "documentos": [
                            _invoiced_source(source, item.customer_name) for source in item.sources
                        ],
                        "hay_mas_documentos": item.sources_truncated,
                    }
                    for item in result.ranking
                ],
            },
            row_count=len(result.ranking),
            sources_truncated=any(item.sources_truncated for item in result.ranking),
        )


class UsualPriceExecutor:
    def __init__(self, use_case: GetUsualPrice) -> None:
        self._use_case = use_case

    async def execute(self, context: ToolContext, arguments: ToolArguments) -> ToolOutput:
        args = expect_arguments(arguments, UsualPriceArgs)
        result = await self._use_case.execute(context.tenant_id, args.concepto)
        if result.price is None:
            return ToolOutput({"resultado": NO_PRICE, "muestras": []})
        price = result.price
        data: dict[str, ToolValue] = {
            "mediana": price.median,
            "minimo": price.minimum,
            "maximo": price.maximum,
            "muestras_que_cuentan": price.sample_count,
            "muestras_atipicas_excluidas": price.excluded_count,
            "fiable": price.is_reliable,
        }
        if not price.is_reliable:
            data["aviso"] = FEW_SAMPLES
        data["muestras"] = [
            {
                **_source(sample.ref),
                "concepto": UntrustedText(sample.description),
                "precio_unitario": sample.unit_price,
                "cantidad": None if sample.quantity is None else sample.quantity.value,
                "unidad": None if sample.unit is None else UntrustedText(sample.unit),
                "atipica": sample.outlier,
            }
            for sample in result.samples
        ]
        data["hay_mas_muestras"] = result.samples_truncated or result.capped
        return ToolOutput(
            data,
            row_count=len(result.samples),
            sources_truncated=result.samples_truncated or result.capped,
        )


class ListInvoicesExecutor:
    def __init__(self, use_case: ListInvoices) -> None:
        self._use_case = use_case

    async def execute(self, context: ToolContext, arguments: ToolArguments) -> ToolOutput:
        args = expect_arguments(arguments, ListInvoicesArgs)
        filters = InvoiceFilters(
            period=_open_period(args.desde, args.hasta),
            customer_id=_resolved_customer(context),
            source=None if args.origen is None else _SOURCES[args.origen],
        )
        result = await self._use_case.execute(context.tenant_id, filters, limit=args.limite)
        return ToolOutput(
            {
                "facturas": [
                    {
                        **_source(
                            item.ref,
                            customer_id=item.customer_id,
                            customer_name=item.customer_name,
                        ),
                        "cliente": _customer(item.customer_id, item.customer_name),
                        "nombre_cliente": UntrustedText(item.customer_name),
                        "base_imponible": item.base,
                        "iva": item.tax,
                        "total": item.total,
                        "rectificativa": (
                            None if item.correction_type is None else item.correction_type.value
                        ),
                        "vencimiento": item.due_date,
                    }
                    for item in result.items
                ],
                "hay_mas": result.truncated,
            },
            row_count=len(result.items),
            sources_truncated=result.truncated,
        )


class ListQuotesExecutor:
    def __init__(self, use_case: ListQuotes) -> None:
        self._use_case = use_case

    async def execute(self, context: ToolContext, arguments: ToolArguments) -> ToolOutput:
        args = expect_arguments(arguments, ListQuotesArgs)
        filters = QuoteFilters(
            period=_open_period(args.desde, args.hasta),
            customer_id=_resolved_customer(context),
            statuses=None if args.estado is None else _QUOTE_STATES[args.estado],
        )
        result = await self._use_case.execute(context.tenant_id, filters, limit=args.limite)
        return ToolOutput(
            {
                "presupuestos": [
                    {
                        **_source(
                            item.ref,
                            customer_id=item.customer_id,
                            customer_name=item.customer_name,
                            quote_status=None if item.status is None else item.status.value,
                        ),
                        "cliente": _customer(item.customer_id, item.customer_name),
                        "nombre_cliente": UntrustedText(item.customer_name),
                        "estado": None if item.status is None else item.status.value,
                        "base_imponible": item.base,
                        "todas_las_lineas_con_precio": item.fully_priced,
                        "valido_hasta": item.valid_until,
                    }
                    for item in result.items
                ],
                "hay_mas": result.truncated,
            },
            row_count=len(result.items),
            sources_truncated=result.truncated,
        )


class OutstandingPaymentsExecutor:
    def __init__(self, use_case: ListOutstandingPayments) -> None:
        self._use_case = use_case

    async def execute(self, context: ToolContext, arguments: ToolArguments) -> ToolOutput:
        args = expect_arguments(arguments, OutstandingPaymentsArgs)
        result = await self._use_case.execute(
            context.tenant_id,
            customer_id=_resolved_customer(context),
            only_overdue=args.solo_vencidas,
        )
        return ToolOutput(
            {
                "hoy": result.today,
                "facturas_pendientes": result.invoice_count,
                "total_pendiente": result.total_pending,
                "total_vencido": result.overdue_pending,
                "facturas": [
                    {
                        **_source(
                            item.ref,
                            customer_id=item.customer_id,
                            customer_name=item.customer_name,
                        ),
                        "cliente": _customer(item.customer_id, item.customer_name),
                        "nombre_cliente": UntrustedText(item.customer_name),
                        "a_cobrar": item.collectible,
                        "cobrado": item.paid,
                        "pendiente": item.pending,
                        "importe_vencido": item.overdue_amount,
                        "vencimiento": item.due_date,
                        "vencida": item.overdue,
                        "dias_vencida": item.days_overdue,
                        "rectificada_por_diferencias": item.corrected_by_difference,
                    }
                    for item in result.items
                ],
                "hay_mas": result.truncated,
            },
            row_count=len(result.items),
            sources_truncated=result.truncated,
        )


def expect_arguments[A: ToolArguments](arguments: ToolArguments, kind: type[A]) -> A:
    if not isinstance(arguments, kind):
        msg = "Parámetros de otra herramienta."
        raise TypeError(msg)
    return arguments


def _resolved_customer(context: ToolContext) -> CustomerId | None:
    customer = context.resolved.get("cliente_id")
    return None if customer is None else CustomerId(customer)


def _customer(customer_id: CustomerId, name: str | None = None) -> EntityRef:
    info = None if not name else EntityInfo(customer_name=name)
    return EntityRef(RefKind.CUSTOMER, customer_id, info)


def period_value(period: DateRange) -> Mapping[str, ToolValue]:
    return {"desde": period.start, "hasta": period.end}


def _open_period(start: date | None, end: date | None) -> DateRange | None:
    if start is None and end is None:
        return None
    return DateRange(start or OPEN_START, end or OPEN_END)


def _source(
    ref: SourceRef,
    *,
    customer_id: CustomerId | None = None,
    customer_name: str | None = None,
    quote_status: str | None = None,
) -> dict[str, ToolValue]:
    """El documento citado: su referencia, su clase, su número y su fecha (RF-CO-03).

    La referencia lleva además, para enseñar la fuente sin otra consulta, su
    número, su fecha, su cliente y el estado del presupuesto (``EntityInfo``).
    """
    number: ToolValue = UntrustedText(ref.number) if ref.kind in _HISTORICAL else ref.number
    info = EntityInfo(
        number=ref.number,
        issue_date=ref.issue_date,
        document_type=_DOCUMENT_TYPES[ref.kind],
        customer_id=customer_id,
        customer_name=customer_name or None,
        quote_status=quote_status,
    )
    return {
        "ref": EntityRef(_REF_KINDS[ref.kind], ref.id, info),
        "clase": ref.kind.value,
        "numero": number,
        "fecha": ref.issue_date,
    }


def _invoiced_source(
    source: InvoicedSource, customer_name: str | None = None
) -> Mapping[str, ToolValue]:
    return {
        **_source(source.ref, customer_id=source.customer_id, customer_name=customer_name),
        "cliente": _customer(source.customer_id, customer_name),
        "base_imponible": source.base,
        "iva": source.tax,
        "total": source.total,
    }


def _amounts(amounts: InvoicedAmounts) -> Mapping[str, ToolValue]:
    return {
        "base_imponible": amounts.base,
        "iva": amounts.tax,
        "total": amounts.total,
        "documentos": amounts.document_count,
    }


def _breakdown(breakdown: InvoicedBreakdown) -> Mapping[str, ToolValue]:
    return {
        **_amounts(breakdown.total),
        "emitidas_con_la_app": _amounts(breakdown.issued),
        "importadas": _amounts(breakdown.imported),
    }


class BoundedQueryExecutor:
    """Traduce para el modelo los errores esperados de una consulta.

    Un cliente o un proveedor que ya no existe, y una consulta que no cabe o no termina a
    tiempo (S6-14), con lo que puede hacer para acotarla.

    ``TooManyDocumentsError`` y ``BillingQueryTimeoutError`` no llevan datos
    de la cuenta: el modelo recibe un texto fijo con lo que puede hacer.
    """

    def __init__(self, inner: ToolExecutor) -> None:
        self._inner = inner

    async def execute(self, context: ToolContext, arguments: ToolArguments) -> ToolOutput:
        try:
            return await self._inner.execute(context, arguments)
        except CustomerNotFoundError:
            raise ToolExecutionError(CUSTOMER_NOT_FOUND) from None
        except SupplierNotFoundError:
            raise ToolExecutionError(SUPPLIER_NOT_FOUND) from None
        except TooManyDocumentsError:
            raise ToolExecutionError(TOO_MANY_DOCUMENTS) from None
        except BillingQueryTimeoutError:
            raise ToolExecutionError(QUERY_TIMEOUT) from None


class SuspicionMarkingExecutor:
    """Marca como sospechoso el resultado que cita algo de un documento sospechoso (S6-06).

    Mira las referencias del resultado: los documentos importados
    (``RefKind.DOCUMENT`` y ``RefKind.PURCHASE``), los clientes y los
    proveedores, también los de cada documento. Si la comprobación falla, la
    herramienta falla: el resultado no llega al modelo sin saber si es
    sospechoso (fallo cerrado).
    """

    def __init__(self, inner: ToolExecutor, sources: SuspiciousSourcesPort) -> None:
        self._inner = inner
        self._sources = sources

    async def execute(self, context: ToolContext, arguments: ToolArguments) -> ToolOutput:
        output = await self._inner.execute(context, arguments)
        if output.suspicious:
            return output
        origins = _Origins()
        origins.collect(output.data)
        if not (origins.documents or origins.customers or origins.suppliers):
            return output
        suspicious = await self._sources.any_suspicious(
            context.tenant_id,
            documents=origins.documents,
            customers=origins.customers,
            suppliers=origins.suppliers,
        )
        return replace(output, suspicious=True) if suspicious else output


@dataclass(slots=True)
class _Origins:
    """Los documentos importados, los clientes y los proveedores que cita un resultado."""

    documents: set[UUID] = field(default_factory=set)
    customers: set[UUID] = field(default_factory=set)
    suppliers: set[UUID] = field(default_factory=set)

    def collect(self, value: ToolValue) -> None:
        """Los de ``value``, a cualquier nivel."""
        match value:
            case EntityRef():
                self._add(value)
            case Mapping():
                for item in value.values():
                    self.collect(item)
            case Sequence() if not isinstance(value, str):
                for item in value:
                    self.collect(item)
            case _:
                pass

    def _add(self, entity: EntityRef) -> None:
        match entity.kind:
            case RefKind.DOCUMENT | RefKind.PURCHASE:
                self.documents.add(entity.id)
            case RefKind.CUSTOMER:
                self.customers.add(entity.id)
            case RefKind.SUPPLIER:
                self.suppliers.add(entity.id)
            case RefKind.INVOICE | RefKind.QUOTE:
                pass
        if entity.info is not None and entity.info.customer_id is not None:
            self.customers.add(entity.info.customer_id)
        if entity.info is not None and entity.info.supplier_id is not None:
            self.suppliers.add(entity.info.supplier_id)


def query_executors(
    uow_factory: UnitOfWorkFactory, clock: Clock, suspicious: SuspiciousSourcesPort
) -> dict[ToolName, ToolExecutor]:
    """Los ejecutores de las siete consultas sobre la facturación, con sus casos de uso.

    Todos detrás de ``BoundedQueryExecutor`` (S6-14) y de
    ``SuspicionMarkingExecutor`` (S6-06).
    """
    executors: dict[ToolName, ToolExecutor] = {
        ToolName.SEARCH_CUSTOMERS: SearchCustomersExecutor(SearchCustomers(uow_factory)),
        ToolName.TOTAL_INVOICED: TotalInvoicedExecutor(TotalInvoiced(uow_factory, clock)),
        ToolName.CUSTOMER_RANKING: CustomerRankingExecutor(RankCustomers(uow_factory, clock)),
        ToolName.USUAL_PRICE: UsualPriceExecutor(GetUsualPrice(uow_factory, clock)),
        ToolName.LIST_INVOICES: ListInvoicesExecutor(ListInvoices(uow_factory, clock)),
        ToolName.LIST_QUOTES: ListQuotesExecutor(ListQuotes(uow_factory, clock)),
        ToolName.OUTSTANDING_PAYMENTS: OutstandingPaymentsExecutor(
            ListOutstandingPayments(uow_factory, clock)
        ),
    }
    return {
        name: SuspicionMarkingExecutor(BoundedQueryExecutor(executor), suspicious)
        for name, executor in executors.items()
    }
