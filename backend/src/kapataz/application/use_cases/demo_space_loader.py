"""Núcleo de la carga del espacio de demostración (RF-CF-04), común a sus tres entradas.

Crea y llena el espacio de la cuenta que recibe, sea cual sea. Por eso la API
no lo importa (contrato de import-linter en ``pyproject.toml``, S3-R-03): allí
la única entrada es ``LoadDemoSpace``, que toma la cuenta del usuario
autenticado. Las que eligen la cuenta por id o por email son de administración
(``admin/``).

El espacio es una cuenta aparte (``tenants.kind = 'demo'``) que apunta a la
cuenta con ``parent_tenant_id``. Su fila de ``tenants`` se da de alta con la
cuenta padre fijada en la transacción: la base de datos solo deja crear el
espacio de la cuenta fijada (migración 0004). El contenido se escribe después
con el espacio fijado: RLS impide que una fila caiga en la cuenta padre o en
otra (ADR-024).

El histórico de ejemplo (RF-IN-09, ADR-017) entra como entraría un PDF
importado: el documento se da de alta con su fichero, se marca leído y el
dominio lo lleva al estado que pide el contenido. Uno aprobado registra su
extracción, se aprueba (el dominio recalcula los motivos de revisión) y guarda
su histórico; uno de un proveedor se aprueba como compra, por el mismo camino
que en la app (``approve_purchase``, RN-14); uno pendiente de revisión registra
su extracción y el dominio decide sus motivos; uno descartado queda como «otro»
con su clase. No pasa por la cola de ingesta: no se llama a ninguna IA. Cada
histórico encola su indexado para la búsqueda (ADR-007), como al aprobar uno
importado; las compras no se indexan.

Una sola transacción, que confirma este núcleo: si algo falla, no queda nada,
y los PDF ya guardados se borran. Si la cuenta ya tiene espacio, falla sin
escribir nada: antes hay que vaciarlo (``EmptyDemoSpace``). Tampoco se carga
mientras queden en el disco los ficheros de la anterior (ADR-039).
"""

from dataclasses import replace
from datetime import datetime
from uuid import uuid4

from kapataz.application.ports.file_storage import FileKey, FileStoragePort
from kapataz.application.ports.purchases import PurchaseUnitOfWork
from kapataz.application.use_cases.demo_space import (
    DemoApproved,
    DemoContent,
    DemoContentBuilder,
    DemoDiscarded,
    DemoImportedDocument,
    DemoPendingReview,
    DemoPurchase,
    LoadedDemoSpace,
)
from kapataz.application.use_cases.documents.approve_document import approve_purchase
from kapataz.application.use_cases.import_document import source_file_key
from kapataz.domain.accounts.errors import (
    DemoSpaceAlreadyExistsError,
    DemoSpaceBeingEmptiedError,
    TenantAlreadyExistsError,
    TenantNotFoundError,
)
from kapataz.domain.accounts.model import Tenant, TenantId
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.documents.content_hash import ContentHash
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import DocumentStatus, SourceDocument


class DemoHistoryWithoutStorageError(Exception):
    """El contenido trae PDF del histórico y no hay dónde guardarlos: un fallo de montaje."""


async def load_demo_space(
    uow: PurchaseUnitOfWork,
    parent_tenant_id: TenantId,
    build: DemoContentBuilder,
    *,
    now: datetime,
    storage: FileStoragePort | None = None,
    unfinished: bool = False,
) -> LoadedDemoSpace:
    """Crea, llena y confirma el espacio en la transacción de ``uow``.

    ``storage`` guarda los PDF del histórico; solo hace falta si el contenido
    los trae. ``unfinished``: aún faltan los envíos y las emisiones, y hasta
    ``finish_demo_load`` no se puede entrar en él.
    """
    saved: list[FileKey] = []
    try:
        loaded = await _load(
            uow,
            parent_tenant_id,
            build,
            now=now,
            storage=storage,
            saved=saved,
            unfinished=unfinished,
        )
        await uow.commit()
    except BaseException:
        # Sin la transacción confirmada, los ficheros sobran.
        if storage is not None:
            for key in saved:
                await storage.delete(key)
        raise
    return loaded


async def _load(
    uow: PurchaseUnitOfWork,
    parent_tenant_id: TenantId,
    build: DemoContentBuilder,
    *,
    now: datetime,
    storage: FileStoragePort | None,
    saved: list[FileKey],
    unfinished: bool,
) -> LoadedDemoSpace:
    await uow.set_tenant(parent_tenant_id)
    parent = await uow.accounts.get_tenant(parent_tenant_id)
    if parent is None:
        raise TenantNotFoundError("La cuenta no existe.")
    demo = Tenant.demo_of(parent, now, loading=unfinished)
    # El alta, con la cuenta padre fijada. La clave primaria (id derivado) y el
    # índice único de la cuenta padre deciden si ya tenía espacio, también si
    # otra carga del mismo espacio ha llegado a la vez y ha ganado.
    try:
        await uow.accounts.add_tenant(demo)
    except TenantAlreadyExistsError:
        raise DemoSpaceAlreadyExistsError(
            "La cuenta ya tiene un espacio de demostración: antes hay que vaciarlo."
        ) from None
    # Después del alta, no antes: si alguien lo vacía mientras tanto, aquí ya se ve.
    if await uow.accounts.has_pending_file_purge(demo.id):
        raise DemoSpaceBeingEmptiedError(
            "Aún se están borrando los ficheros de la demostración anterior."
        )
    # Desde aquí, todo en el espacio de demostración.
    await uow.set_tenant(demo.id)
    content = build(demo.id)
    await uow.professional.save(content.professional)
    for customer in content.customers:
        await uow.customers.add(customer)
    for item in content.catalog:
        await uow.catalog.add(item)
    for quote in content.quotes:
        await uow.quotes.add(quote)
        if quote.last_sent_version is not None:
            await uow.indexing_queue.enqueue_quote(demo.id, quote.id)
    statuses = await _load_history(uow, demo.id, content, now=now, storage=storage, saved=saved)
    purchases = sum(isinstance(item.outcome, DemoPurchase) for item in content.history)
    return LoadedDemoSpace(
        parent_tenant_id=parent.id,
        demo_tenant_id=demo.id,
        loaded_at=now,
        customers=len(content.customers),
        catalog_items=len(content.catalog),
        quotes=len(content.quotes),
        historical_documents=statuses.count(DocumentStatus.APPROVED) - purchases,
        purchases=purchases,
        documents_in_review=sum(status in _IN_REVIEW for status in statuses),
        discarded_documents=statuses.count(DocumentStatus.DISCARDED),
        billing=content.billing,
    )


_IN_REVIEW = frozenset({DocumentStatus.NEEDS_REVIEW, DocumentStatus.READY})


async def _load_history(
    uow: PurchaseUnitOfWork,
    demo_id: TenantId,
    content: DemoContent,
    *,
    now: datetime,
    storage: FileStoragePort | None,
    saved: list[FileKey],
) -> list[DocumentStatus]:
    """Carga los documentos importados y devuelve el estado en que ha quedado cada uno."""
    if not content.history:
        return []
    if storage is None:
        msg = "El histórico de ejemplo trae PDF y la carga no tiene dónde guardarlos."
        raise DemoHistoryWithoutStorageError(msg)
    statuses: list[DocumentStatus] = []
    for item in content.history:
        document = SourceDocument.upload(
            id=SourceDocumentId(uuid4()),
            tenant_id=demo_id,
            filename=item.filename,
            content_hash=ContentHash.of(item.content),
            at=now,
        )
        # Antes que el fichero: un PDF repetido falla aquí (RF-IN-07).
        await uow.documents.add(document)
        key = source_file_key(document)
        await storage.save(key, item.content)
        saved.append(key)
        loaded = await _load_document(uow, document, item, content.professional.tax_id, now=now)
        statuses.append(loaded.status)
    return statuses


async def _load_document(
    uow: PurchaseUnitOfWork,
    document: SourceDocument,
    item: DemoImportedDocument,
    professional_tax_id: TaxId | None,
    *,
    now: datetime,
) -> SourceDocument:
    """Lleva el documento a su estado con el dominio y lo guarda con lo que salga de él."""
    read = document.mark_read(item.text_source)
    outcome = item.outcome
    if isinstance(outcome, DemoDiscarded):
        discarded = read.discard_as_other(outcome.other)
        await uow.documents.save(discarded)
        return discarded
    # Los motivos, y con ellos el estado, los calcula el dominio.
    reviewed = read.record_extraction(
        replace(outcome.extraction, created_at=now), professional_tax_id=professional_tax_id
    )
    match outcome:
        case DemoPendingReview():
            await uow.documents.save(reviewed)
            return reviewed
        # Se aprueba sin aceptar ningún motivo: uno que no cuadre no entra aprobado.
        case DemoPurchase():
            return await approve_purchase(uow, reviewed, None, frozenset(), now)
        case DemoApproved(customer_id=customer_id):
            approved, historical = reviewed.approve(
                historical_id=uuid4(), customer_id=customer_id, at=now
            )
            await uow.documents.save(approved)
            await uow.historical.add(historical)
            await uow.indexing_queue.enqueue(read.tenant_id, read.id)
            return approved
