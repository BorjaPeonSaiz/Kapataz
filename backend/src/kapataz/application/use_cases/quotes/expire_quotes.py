"""Caducar los presupuestos enviados cuya validez ya pasó (RF-PR-04, ADR-034).

Lo lanza cada día la tarea periódica del worker (``kapataz.expire_quotes``),
cuenta por cuenta y cada una en su transacción, como la retención de las
conversaciones. El día es el de España, con el ``Clock``. Actor ``system`` en
el registro (ADR-035). Si alguien cambia un presupuesto mientras tanto
(``QuoteModifiedError``), esa cuenta se vuelve a intentar al día siguiente.
"""

from collections.abc import Callable
from uuid import UUID, uuid4

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.quotes.common import record_event
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.audit.model import AuditActor, AuditEventType
from kapataz.domain.clock import Clock
from kapataz.domain.spain_time import spain_date


class ExpireQuotes:
    def __init__(
        self, uow_factory: UnitOfWorkFactory, clock: Clock, new_id: Callable[[], UUID] = uuid4
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._new_id = new_id

    async def accounts(self) -> tuple[TenantId, ...]:
        """Las cuentas con usuarios. Los espacios de demostración no caducan (son un decorado)."""
        async with self._uow_factory() as uow:
            return await uow.accounts.tenant_ids_with_users()

    async def execute(self, tenant_id: TenantId) -> int:
        """Caduca los de una cuenta en una transacción; devuelve cuántos."""
        today = spain_date(self._clock.now())
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            expired = 0
            for quote_id in await uow.quotes.expirable(today):
                quote = await uow.quotes.get(quote_id)
                if quote is None or not quote.is_expired_on(today):
                    continue
                saved = await uow.quotes.save(quote.expire(clock=self._clock))
                await record_event(
                    uow,
                    tenant_id=tenant_id,
                    user_id=None,
                    event_type=AuditEventType.QUOTE_EXPIRED,
                    quote=saved,
                    clock=self._clock,
                    new_id=self._new_id,
                    details={"version": saved.current_version.version},
                    actor=AuditActor.SYSTEM,
                )
                expired += 1
            await uow.commit()
        return expired
