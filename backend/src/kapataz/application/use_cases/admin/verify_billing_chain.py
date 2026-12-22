"""Verificar la cadena de registros de facturación de una cuenta (RN-F-07, ADR-012).

La usa ``kapataz-admin verify-billing-chain --account-id``. Lee lo guardado tal
cual, sin bloquear ni escribir nada, y devuelve todas
las anomalías (``domain.billing.chain_audit``). Ejecutarla de forma periódica
y avisar cuando falla es del Bloque 12 («Integridad visible»): por eso deja un
aviso en el log, solo con el id de la cuenta y los conteos, que es lo que
vigilará la alerta.

Es de administración: la cuenta la elige quien opera, así que la API no la
importa (contrato de import-linter sobre ``application.use_cases.admin``).
"""

import logging
from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass

from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.domain.accounts.errors import TenantNotFoundError
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.chain_audit import AnomalyKind, ChainAnomaly, audit_chain
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.billing.invoice import Invoice
from kapataz.domain.clock import Clock
from kapataz.domain.errors import DomainError

_log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ChainReport:
    records: int
    issued_invoices: int
    anomalies: tuple[ChainAnomaly, ...]

    @property
    def is_intact(self) -> bool:
        return not self.anomalies


class VerifyBillingChain:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(self, tenant_id: TenantId) -> ChainReport:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            if await uow.accounts.get_tenant(tenant_id) is None:
                raise TenantNotFoundError("La cuenta no existe.")
            chain = await uow.billing_chain.stored()
            issued = await uow.invoices.issued_ids()
            cited = {record.invoice_id for record in chain.records}
            invoices = await _readable(uow, issued | cited)
        anomalies = audit_chain(chain, issued=issued, invoices=invoices, now=self._clock.now())
        if anomalies:
            counts = Counter(anomaly.kind for anomaly in anomalies)
            _log.warning(
                "cadena_de_facturacion_con_anomalias tenant_id=%s anomalias=%d clases=%s",
                tenant_id,
                len(anomalies),
                ",".join(f"{kind.value}:{counts[kind]}" for kind in AnomalyKind if counts[kind]),
            )
        return ChainReport(
            records=len(chain.records), issued_invoices=len(issued), anomalies=anomalies
        )


async def _readable(
    uow: UnitOfWork, invoice_ids: Collection[InvoiceId]
) -> dict[InvoiceId, Invoice]:
    """Las facturas que se pueden leer. Una alterada que el dominio no admite se queda fuera.

    Así su registro sale con el contenido que no cuadra, en vez de parar la
    verificación de toda la cadena.
    """
    readable: dict[InvoiceId, Invoice] = {}
    for invoice_id in sorted(invoice_ids, key=str):
        try:
            invoice = await uow.invoices.get(invoice_id)
        except (DomainError, ValueError):
            continue
        if invoice is not None:
            readable[invoice_id] = invoice
    return readable
