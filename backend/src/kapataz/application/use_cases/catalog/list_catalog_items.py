"""Conceptos del catálogo, activos o archivados, por orden alfabético (§9.1 de ``docs/07``)."""

from typing import Final

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.catalog.model import MAX_CONCEPT_LENGTH, CatalogItem

# Un catálogo de oficio tiene decenas o cientos de conceptos: una sola página.
MAX_CATALOG_ITEMS: Final = 500


class ListCatalogItems:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(
        self, tenant_id: TenantId, *, archived: bool = False, search: str | None = None
    ) -> tuple[CatalogItem, ...]:
        wanted = " ".join(search.split()) if search else None
        if wanted is not None and len(wanted) > MAX_CONCEPT_LENGTH:
            msg = f"La búsqueda tiene como mucho {MAX_CONCEPT_LENGTH} caracteres."
            raise ValueError(msg)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await uow.catalog.list_items(
                archived=archived, search=wanted or None, limit=MAX_CATALOG_ITEMS
            )
