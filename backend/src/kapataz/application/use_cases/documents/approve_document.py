"""Aprobar un documento revisado: empieza a contar (RF-IN-06, RN-08, ADR-017, ADR-036).

Uno propio pasa al histórico de ventas; uno de un proveedor, a las compras. Son
caminos distintos a propósito (RN-14). Una transacción, con el documento
bloqueado:

1. Se busca otra vez un posible duplicado (RF-IN-05), se comparan otra vez los
   NIF con «Mis datos» (RN-14) y el dominio aprueba:
   vuelve a calcular los motivos de revisión y exige que
   no quede ninguno que bloquee ni ninguno sin aceptar (``acknowledged``). De
   ahí sale el histórico, de solo lectura y sin serie, contador ni registro
   de facturación (RN-F-08).
2. Se decide el cliente (RF-IN-08):
   - si el usuario ha confirmado uno (una fusión propuesta por similitud de
     nombre, o el que él elija), ese; tiene que ser de la cuenta y, si el
     documento trae un NIF válido, no puede tener otro NIF ni ser distinto del
     cliente que ya tiene ese NIF;
   - si no, con un NIF válido, el cliente de la cuenta con ese NIF;
   - si no hay ninguno, un cliente nuevo con el nombre, el NIF válido (si lo
     hay) y el domicilio impresos.
3. Se guardan el documento aprobado, el cliente nuevo si lo hay y el
   histórico. La base de datos comprueba al confirmar que un aprobado tiene
   su histórico y que el histórico es de un documento aprobado (KZF08).
4. Se encola su indexado para la búsqueda (ADR-007), en la misma
   transacción: si la aprobación no se confirma, no queda tarea.

Con un documento de un proveedor, lo mismo con su proveedor (RF-CM-02), cuyo
NIF puede ser extranjero, y sin el último paso: las compras no entran en la
búsqueda de trabajos parecidos (RN-14).

Con ``quick`` (confirmar desde el resumen, sin abrir la revisión), solo vale
para un PDF con texto y sin ningún motivo. Se vuelve a comprobar aquí: el
documento puede haber cambiado en otra pestaña. Por lo mismo, ``quick`` es la
extracción que enseñó el resumen: si la vigente es otra, el usuario confirmaría
unos datos que no ha visto (S9b-23).

Aprobar cambia los datos de la cuenta: hace falta la suscripción activa (RN-12).
"""

from dataclasses import replace
from datetime import datetime
from uuid import uuid4

from kapataz.application.ports.documents import Historical
from kapataz.application.ports.persistence import UnitOfWork
from kapataz.application.ports.purchases import PurchaseUnitOfWork, PurchaseUnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import (
    CustomerMismatchError,
    CustomerNotFoundError,
    PartyNotAllowedError,
    QuickConfirmNotAllowedError,
    SupplierMismatchError,
    SupplierNotFoundError,
    document_for_update,
    recheck,
    require_active_subscription,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.clock import Clock
from kapataz.domain.customers.model import Customer, CustomerId
from kapataz.domain.documents.ids import ExtractionId, SourceDocumentId
from kapataz.domain.documents.review import ReviewReasonCode
from kapataz.domain.documents.source_document import SourceDocument
from kapataz.domain.purchases.confirmation import purchase_from
from kapataz.domain.purchases.ids import PurchaseDocumentId, SupplierId
from kapataz.domain.purchases.supplier import Supplier, SupplierTaxId


class ApproveDocument:
    def __init__(
        self, uow_factory: PurchaseUnitOfWorkFactory, clock: Clock, subscriptions: SubscriptionPort
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._subscriptions = subscriptions

    async def execute(
        self,
        tenant_id: TenantId,
        document_id: SourceDocumentId,
        *,
        acknowledged: frozenset[ReviewReasonCode] = frozenset(),
        customer_id: CustomerId | None = None,
        supplier_id: SupplierId | None = None,
        quick: ExtractionId | None = None,
    ) -> SourceDocument:
        await require_active_subscription(self._subscriptions, tenant_id)
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            document = await recheck(uow, await document_for_update(uow, document_id))
            if quick is not None and not (
                document.quick_confirm
                and document.extraction is not None
                and document.extraction.id == quick
            ):
                raise QuickConfirmNotAllowedError("Este documento hay que revisarlo.")
            if document.kind is not None and document.kind.is_supplier:
                if customer_id is not None:
                    raise PartyNotAllowedError("Una compra no se enlaza con un cliente.")
                approved = await approve_purchase(uow, document, supplier_id, acknowledged, now)
                await uow.commit()
                return approved
            if supplier_id is not None:
                raise PartyNotAllowedError("Un documento tuyo no se enlaza con un proveedor.")
            # El id de un cliente nuevo, por si hace falta: el dominio aprueba
            # antes de mirar los clientes, para que un motivo pendiente se vea
            # antes que cualquier problema con el cliente.
            new_customer_id = CustomerId(uuid4())
            approved, historical = document.approve(
                historical_id=uuid4(),
                customer_id=new_customer_id,
                acknowledged=acknowledged,
                at=now,
            )
            linked = await _linked_customer(uow, historical, customer_id)
            if linked is None:
                party = historical.customer
                await uow.customers.add(
                    Customer(
                        id=new_customer_id,
                        tenant_id=tenant_id,
                        name=party.name,
                        tax_id=party.valid_tax_id,
                        address=party.address,
                        created_at=now,
                    )
                )
            else:
                historical = replace(historical, customer_id=linked.id)
            await uow.documents.save(approved)
            await uow.historical.add(historical)
            await uow.indexing_queue.enqueue(tenant_id, document_id)
            await uow.commit()
        return approved


async def approve_purchase(
    uow: PurchaseUnitOfWork,
    document: SourceDocument,
    chosen_id: SupplierId | None,
    acknowledged: frozenset[ReviewReasonCode],
    now: datetime,
) -> SourceDocument:
    """Aprueba y guarda la compra y su proveedor. Confirma la transacción quien llama.

    La usa también la carga del espacio de demostración (RF-CF-04).
    """
    approved, extraction = document.confirm(acknowledged=acknowledged, at=now)
    new_supplier_id = SupplierId(uuid4())
    purchase = purchase_from(
        extraction,
        purchase_id=PurchaseDocumentId(uuid4()),
        tenant_id=document.tenant_id,
        source_document_id=document.id,
        supplier_id=new_supplier_id,
        approved_at=now,
    )
    printed = extraction.issuer
    tax_id = (
        None if printed.tax_id.value is None else SupplierTaxId.from_printed(printed.tax_id.value)
    )
    linked = await _linked_supplier(uow, tax_id, chosen_id)
    if linked is None:
        await uow.suppliers.add(
            Supplier(
                id=new_supplier_id,
                tenant_id=document.tenant_id,
                # El nombre es obligatorio para aprobar (``falta_dato``).
                name=printed.name.value or "",
                tax_id=tax_id,
                address=printed.address.value,
                created_at=now,
            )
        )
    else:
        purchase = replace(purchase, supplier_id=linked.id)
    await uow.documents.save(approved)
    await uow.purchases.add(purchase)
    return approved


async def _linked_supplier(
    uow: PurchaseUnitOfWork, tax_id: SupplierTaxId | None, chosen_id: SupplierId | None
) -> Supplier | None:
    """El proveedor existente con el que se enlaza, o None si hay que crear uno."""
    by_tax_id = None if tax_id is None else await uow.suppliers.get_by_tax_id(tax_id)
    if chosen_id is None:
        return by_tax_id
    chosen = await uow.suppliers.get(chosen_id)
    if chosen is None:
        raise SupplierNotFoundError("El proveedor no existe.")
    other_tax_id = chosen.tax_id is not None and tax_id is not None and chosen.tax_id != tax_id
    if other_tax_id or (by_tax_id is not None and by_tax_id.id != chosen.id):
        raise SupplierMismatchError("El documento trae el NIF de otro proveedor.")
    return chosen


async def _linked_customer(
    uow: UnitOfWork, historical: Historical, chosen_id: CustomerId | None
) -> Customer | None:
    """El cliente existente con el que se enlaza, o None si hay que crear uno."""
    tax_id = historical.customer.valid_tax_id
    by_tax_id = None if tax_id is None else await uow.customers.get_by_tax_id(tax_id)
    if chosen_id is None:
        return by_tax_id
    chosen = await uow.customers.get(chosen_id)
    if chosen is None:
        raise CustomerNotFoundError("El cliente no existe.")
    other_tax_id = chosen.tax_id is not None and tax_id is not None and chosen.tax_id != tax_id
    if other_tax_id or (by_tax_id is not None and by_tax_id.id != chosen.id):
        msg = "El documento trae el NIF de otro cliente."
        raise CustomerMismatchError(msg)
    return chosen
