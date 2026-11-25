"""Clientes con los que enlazar un documento al aprobarlo (RF-IN-08).

Los clientes se deduplican por NIF: si el documento trae un NIF válido y la
cuenta ya tiene ese cliente, es ese. Si no, se proponen fusiones por
similitud del nombre impreso (trigramas sin acentos ni mayúsculas) que el
usuario confirma al aprobar; sin confirmación, se crea un cliente nuevo.
Solo propone: no escribe nada.
"""

from dataclasses import dataclass
from typing import Final

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.documents.common import DocumentNotFoundError
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.customers.errors import InvalidTaxIdError
from kapataz.domain.customers.model import Customer
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.documents.ids import SourceDocumentId

# Umbral de pg_trgm por defecto: «Marta López» propone «Marta López García».
MIN_NAME_SIMILARITY: Final = 0.3
MAX_CANDIDATES: Final = 5


@dataclass(frozen=True, slots=True)
class CustomerProposal:
    """``same_tax_id``: el cliente con el NIF del documento. ``similar``: por nombre, sin él."""

    same_tax_id: Customer | None
    similar: tuple[Customer, ...]


class ProposeCustomers:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, tenant_id: TenantId, document_id: SourceDocumentId) -> CustomerProposal:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            document = await uow.documents.get(document_id)
            if document is None:
                raise DocumentNotFoundError("El documento no existe.")
            if document.extraction is None:
                return CustomerProposal(None, ())
            printed = document.extraction.customer
            tax_id = _valid_tax_id(printed.tax_id.value)
            same = None if tax_id is None else await uow.customers.get_by_tax_id(tax_id)
            name = printed.name.value
            similar = (
                ()
                if name is None
                else await uow.customers.find_similar_by_name(
                    name, min_similarity=MIN_NAME_SIMILARITY, limit=MAX_CANDIDATES + 1
                )
            )
        others = tuple(c for c in similar if same is None or c.id != same.id)
        return CustomerProposal(same, others[:MAX_CANDIDATES])


def _valid_tax_id(printed: str | None) -> TaxId | None:
    if printed is None:
        return None
    try:
        return TaxId(printed)
    except InvalidTaxIdError:
        return None
