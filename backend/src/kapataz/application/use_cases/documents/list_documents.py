"""Listado de los documentos de la cuenta, del más reciente al más antiguo (RF-IN-01, RF-IN-06).

Paginación por clave: la página siguiente empieza detrás del último documento
de la anterior (``DocumentCursor``). Se pide uno más de los que caben para
saber si hay otra página sin contar la tabla entera.
"""

from dataclasses import dataclass
from typing import Final

from kapataz.application.ports.documents import DocumentCursor, DocumentSummary
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.source_document import DocumentStatus

DEFAULT_PAGE_SIZE: Final = 50
MAX_PAGE_SIZE: Final = 100


@dataclass(frozen=True, slots=True)
class DocumentPage:
    items: tuple[DocumentSummary, ...]
    next_cursor: DocumentCursor | None


class ListDocuments:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(
        self,
        tenant_id: TenantId,
        *,
        statuses: frozenset[DocumentStatus] | None = None,
        kinds: frozenset[DocumentKind] | None = None,
        after: DocumentCursor | None = None,
        limit: int = DEFAULT_PAGE_SIZE,
    ) -> DocumentPage:
        if not 1 <= limit <= MAX_PAGE_SIZE:
            msg = f"Una página tiene de 1 a {MAX_PAGE_SIZE} documentos."
            raise ValueError(msg)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            rows = await uow.documents.list_page(
                statuses=statuses or None, kinds=kinds or None, after=after, limit=limit + 1
            )
        items = rows[:limit]
        if len(rows) <= limit:
            return DocumentPage(items, None)
        last = items[-1]
        return DocumentPage(items, DocumentCursor(last.uploaded_at, last.id))
