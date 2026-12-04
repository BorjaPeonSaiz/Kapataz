"""``buscar_clientes(texto)``: clientes cuyo nombre se parece al texto (RF-CO-04, RF-CO-05).

Es el paso previo a toda consulta de un cliente: el modelo no conoce los ids.
Con más de un candidato, el agente pregunta cuál es en lugar de suponer
(RF-CO-05). Sin ninguno, lo dice (RF-CO-06).
"""

from dataclasses import dataclass
from typing import Final

from kapataz.application.ports.billing_queries import MAX_CUSTOMER_SEARCH_LENGTH, CustomerMatch
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.queries.common import check_limit
from kapataz.domain.accounts.model import TenantId

DEFAULT_CUSTOMER_MATCHES: Final = 5
MAX_CUSTOMER_MATCHES: Final = 10


@dataclass(frozen=True, slots=True)
class CustomerSearchResult:
    """Candidatos del más parecido al menos; vacío si no hay ninguno."""

    matches: tuple[CustomerMatch, ...]


class SearchCustomers:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(
        self, tenant_id: TenantId, text: str, *, limit: int = DEFAULT_CUSTOMER_MATCHES
    ) -> CustomerSearchResult:
        check_limit(limit, MAX_CUSTOMER_MATCHES)
        wanted = " ".join(text.split())
        if not 1 <= len(wanted) <= MAX_CUSTOMER_SEARCH_LENGTH:
            msg = f"El texto del cliente tiene de 1 a {MAX_CUSTOMER_SEARCH_LENGTH} caracteres."
            raise ValueError(msg)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            matches = await uow.billing_queries.search_customers(wanted, limit=limit)
        return CustomerSearchResult(matches)
