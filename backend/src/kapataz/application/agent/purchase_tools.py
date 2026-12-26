"""Ejecutores de las consultas de compras (ADR-036, RF-CM-03, RF-CM-04).

Como los de ``query_tools``, con sus casos de uso y sus mismas envolturas. La
compra se cita por su documento original (``source_documents.id``) y con su
propia clase de referencia (``RefKind.PURCHASE``): ninguna herramienta de
escritura la admite, así que nunca es el origen de un precio propuesto (RN-14).
El precio de coste es interno (RN-15): solo sale en la respuesta del chat.
"""

from collections.abc import Mapping
from typing import Final

from kapataz.application.agent.executors import ToolContext, ToolExecutor
from kapataz.application.agent.query_tools import (
    BoundedQueryExecutor,
    SuspicionMarkingExecutor,
    expect_arguments,
    period_value,
)
from kapataz.application.agent.references import DocumentType, EntityInfo, EntityRef, RefKind
from kapataz.application.agent.results import (
    ToolExecutionError,
    ToolOutput,
    ToolValue,
    UntrustedText,
)
from kapataz.application.agent.tool_specs import (
    CostPriceArgs,
    SearchSuppliersArgs,
    ToolArguments,
    TotalPurchasedArgs,
)
from kapataz.application.ports.billing_queries import DateRange
from kapataz.application.ports.pseudonymizer import ALIAS_PATTERN
from kapataz.application.ports.purchase_queries import PurchaseRef, PurchaseSummary
from kapataz.application.ports.purchases import PurchaseUnitOfWorkFactory
from kapataz.application.ports.suspicious_sources import SuspiciousSourcesPort
from kapataz.application.use_cases.purchases.find_suppliers import FindSuppliers
from kapataz.application.use_cases.purchases.get_cost_price import CostPriceItem, GetCostPrice
from kapataz.application.use_cases.purchases.total_purchased import (
    PurchaseGrouping,
    TotalPurchased,
)
from kapataz.domain.assistant.tools import ToolName
from kapataz.domain.purchases.ids import SupplierId
from kapataz.domain.purchases.model import CostPriceKind, PurchaseKind
from kapataz.domain.purchases.totals import PurchaseTotals

NO_SUPPLIERS: Final = "Ningún proveedor se llama así."
NO_COST_PRICE: Final = "No hay ninguna compra con precio de ese concepto."
HIDDEN_CONCEPT: Final = (
    "No se puede buscar por ese dato: pide al autónomo el nombre del material en lugar de la "
    "referencia."
)
# Lo que se enseña al modelo de un texto impreso por el proveedor, que admite 1.000 caracteres.
MAX_SHOWN_TEXT: Final = 200

_DOCUMENT_TYPES: Final = {
    PurchaseKind.INVOICE: DocumentType.INVOICE,
    PurchaseKind.DELIVERY_NOTE: DocumentType.DELIVERY_NOTE,
    PurchaseKind.OFFER: DocumentType.OFFER,
}
# Lo que lee el modelo.
_KIND_NAMES: Final = {
    PurchaseKind.INVOICE: "factura_de_compra",
    PurchaseKind.DELIVERY_NOTE: "albaran",
    PurchaseKind.OFFER: "presupuesto_o_tarifa",
}
_PRICE_KINDS: Final = {CostPriceKind.PAID: "pagado", CostPriceKind.OFFER: "oferta"}


class SearchSuppliersExecutor:
    def __init__(self, use_case: FindSuppliers) -> None:
        self._use_case = use_case

    async def execute(self, context: ToolContext, arguments: ToolArguments) -> ToolOutput:
        args = expect_arguments(arguments, SearchSuppliersArgs)
        matches = await self._use_case.execute(context.tenant_id, args.texto)
        if not matches:
            return ToolOutput({"resultado": NO_SUPPLIERS, "proveedores": []})
        return ToolOutput(
            {
                "proveedores": [
                    {
                        "proveedor": _supplier(match.id, match.name),
                        "nombre": UntrustedText(match.name),
                    }
                    for match in matches
                ]
            },
            row_count=len(matches),
        )


class TotalPurchasedExecutor:
    def __init__(self, use_case: TotalPurchased) -> None:
        self._use_case = use_case

    async def execute(self, context: ToolContext, arguments: ToolArguments) -> ToolOutput:
        args = expect_arguments(arguments, TotalPurchasedArgs)
        result = await self._use_case.execute(
            context.tenant_id,
            period=DateRange(args.desde, args.hasta),
            supplier_id=_resolved_supplier(context),
            group_by=None if args.agrupar_por is None else PurchaseGrouping(args.agrupar_por),
        )
        data: dict[str, ToolValue] = {
            "periodo": period_value(result.period),
            "comprado": _totals(result.totals),
        }
        if result.supplier_id is not None:
            data["proveedor"] = _supplier(result.supplier_id)
        if result.groups:
            data["desglose"] = [
                {
                    **({"periodo": period_value(group.period)} if group.period is not None else {}),
                    **(
                        {
                            "proveedor": _supplier(group.supplier_id, group.supplier_name),
                            "nombre": UntrustedText(group.supplier_name or ""),
                        }
                        if group.supplier_id is not None
                        else {}
                    ),
                    "comprado": _totals(group.totals),
                }
                for group in result.groups
            ]
            data["hay_mas_grupos"] = result.groups_truncated
        data["documentos"] = [_counted(source) for source in result.sources]
        data["hay_mas_documentos"] = result.sources_truncated
        return ToolOutput(
            data, row_count=len(result.sources), sources_truncated=result.sources_truncated
        )


class CostPriceExecutor:
    def __init__(self, use_case: GetCostPrice) -> None:
        self._use_case = use_case

    async def execute(self, context: ToolContext, arguments: ToolArguments) -> ToolOutput:
        args = expect_arguments(arguments, CostPriceArgs)
        if ALIAS_PATTERN.search(args.concepto):
            # Buscarlo daría un «no hay ninguna compra» falso.
            raise ToolExecutionError(HIDDEN_CONCEPT)
        result = await self._use_case.execute(
            context.tenant_id, args.concepto, supplier_id=_resolved_supplier(context)
        )
        if not result.prices:
            return ToolOutput(
                {"resultado": NO_COST_PRICE, "precios": [], "hay_mas": result.truncated},
                sources_truncated=result.truncated,
            )
        return ToolOutput(
            {"precios": [_price(item) for item in result.prices], "hay_mas": result.truncated},
            row_count=len(result.prices),
            sources_truncated=result.truncated,
        )


def _resolved_supplier(context: ToolContext) -> SupplierId | None:
    supplier = context.resolved.get("proveedor_id")
    return None if supplier is None else SupplierId(supplier)


def _supplier(supplier_id: SupplierId, name: str | None = None) -> EntityRef:
    info = None if not name else EntityInfo(supplier_name=name)
    return EntityRef(RefKind.SUPPLIER, supplier_id, info)


def _document(
    ref: PurchaseRef, supplier_id: SupplierId, supplier_name: str
) -> dict[str, ToolValue]:
    """La compra citada: su referencia, su clase, su número, su fecha y su proveedor."""
    info = EntityInfo(
        number=ref.number,
        issue_date=ref.issue_date,
        document_type=_DOCUMENT_TYPES[ref.kind],
        supplier_id=supplier_id,
        supplier_name=supplier_name,
    )
    return {
        "ref": EntityRef(RefKind.PURCHASE, ref.source_document_id, info),
        "clase": _KIND_NAMES[ref.kind],
        "numero": _printed(ref.number),
        "fecha": ref.issue_date,
        "proveedor": _supplier(supplier_id, supplier_name),
        "nombre_proveedor": UntrustedText(supplier_name),
    }


def _printed(text: str | None) -> UntrustedText | None:
    return None if text is None else UntrustedText(text[:MAX_SHOWN_TEXT])


def _counted(source: PurchaseSummary) -> Mapping[str, ToolValue]:
    return {
        **_document(source.ref, source.supplier_id, source.supplier_name),
        "base_imponible": source.base,
        "iva": source.tax,
        "total": source.total,
        "abono": source.is_credit_note,
    }


def _price(item: CostPriceItem) -> Mapping[str, ToolValue]:
    return {
        "precio_unitario_sin_iva": item.price.unit_price,
        "unidad": _printed(item.price.unit),
        "tipo": _PRICE_KINDS[item.price.kind],
        "concepto": _printed(item.description),
        "referencia_articulo": _printed(item.item_reference),
        "hay_otros_articulos": item.has_other_items,
        **_document(item.ref, item.supplier_id, item.supplier_name),
    }


def _totals(totals: PurchaseTotals) -> Mapping[str, ToolValue]:
    return {
        "base_imponible": totals.base,
        "iva": totals.tax,
        "total": totals.total,
        "documentos": len(totals.documents),
    }


def purchase_executors(
    uow_factory: PurchaseUnitOfWorkFactory, suspicious: SuspiciousSourcesPort
) -> dict[ToolName, ToolExecutor]:
    """Los ejecutores de las tres consultas de compras, con las envolturas de las de ventas."""
    executors: dict[ToolName, ToolExecutor] = {
        ToolName.SEARCH_SUPPLIERS: SearchSuppliersExecutor(FindSuppliers(uow_factory)),
        ToolName.TOTAL_PURCHASED: TotalPurchasedExecutor(TotalPurchased(uow_factory)),
        ToolName.COST_PRICE: CostPriceExecutor(GetCostPrice(uow_factory)),
    }
    return {
        name: SuspicionMarkingExecutor(BoundedQueryExecutor(executor), suspicious)
        for name, executor in executors.items()
    }
