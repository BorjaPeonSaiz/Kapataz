"""Uso de IA de la cuenta fijada (``ai_usage``, migración 0008, ADR-028).

Como el resto de repositorios de negocio, filtra por la cuenta de la unidad de
trabajo y RLS lo vuelve a hacer. Las reglas (qué cuenta, el periodo y si cabe
otra petición) son del dominio y de ``AiUsageMeter``: aquí solo se leen y se
escriben filas.

El tope global (ADR-028) es la excepción: suma todas las cuentas, y RLS no lo
deja hacer con una consulta. Lo hace la función ``global_ai_usage`` de la
migración 0017, que solo devuelve las sumas.
"""

from datetime import datetime
from typing import Final
from uuid import UUID

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from kapataz.application.ports.ai_usage import AiUsageEntry, AiUsageStatus, AiUsageTotals
from kapataz.domain.ai_usage.model import AiLimits, TokenCount
from kapataz.infrastructure.persistence.platform_repository import model_prices
from kapataz.infrastructure.persistence.tables import AiUsageRow, PlatformSettingsRow, TenantRow
from kapataz.infrastructure.persistence.tenant_scope import TenantScope

# Una consulta literal: ningún trozo del SQL se construye en tiempo de ejecución.
_GLOBAL_USAGE: Final = text(
    "SELECT input_tokens, output_tokens, cache_creation_input_tokens, "
    "cache_read_input_tokens, reserved_tokens "
    "FROM public.global_ai_usage(:period_start, :pending_since)"
)


class SqlAiUsageRepository:
    def __init__(self, session: AsyncSession, scope: TenantScope) -> None:
        self._session = session
        self._scope = scope

    async def limits(self) -> AiLimits:
        own = select(TenantRow.ai_token_limit).where(TenantRow.id == self._scope.tenant_id)
        limit, default, platform, prices = (
            await self._session.execute(
                select(
                    own.scalar_subquery(),
                    PlatformSettingsRow.ai_account_token_limit,
                    PlatformSettingsRow.ai_global_token_limit,
                    PlatformSettingsRow.allowed_models[PlatformSettingsRow.claude_model],
                ).where(PlatformSettingsRow.id == 1)
            )
        ).one()
        return AiLimits.of(
            own=limit,
            default=default,
            platform=platform,
            prices=None if prices is None else model_prices(prices),
        )

    async def lock_account(self) -> None:
        # FOR NO KEY UPDATE sobre la fila de la cuenta: las peticiones de la
        # misma cuenta se esperan entre sí; las claves foráneas hacia tenants
        # (FOR KEY SHARE) y las demás cuentas, no. Basta el UPDATE de la columna
        # name que ya tiene la app (migración 0004).
        await self._session.execute(
            select(TenantRow.id)
            .where(TenantRow.id == self._scope.tenant_id)
            .with_for_update(key_share=True)
        )

    async def totals_since(self, start: datetime, *, pending_since: datetime) -> AiUsageTotals:
        pending = AiUsageRow.status == AiUsageStatus.PENDING.value
        row = (
            await self._session.execute(
                select(
                    func.coalesce(func.sum(AiUsageRow.input_tokens), 0),
                    func.coalesce(func.sum(AiUsageRow.output_tokens), 0),
                    func.coalesce(func.sum(AiUsageRow.cache_creation_input_tokens), 0),
                    func.coalesce(func.sum(AiUsageRow.cache_read_input_tokens), 0),
                    func.coalesce(
                        func.sum(AiUsageRow.reserved_tokens).filter(
                            pending, AiUsageRow.started_at >= pending_since
                        ),
                        0,
                    ),
                ).where(
                    AiUsageRow.tenant_id == self._scope.tenant_id,
                    AiUsageRow.started_at >= start,
                )
            )
        ).one()
        input_tokens, output_tokens, cache_creation, cache_read, reserved = row
        # Una petición en curso aún no tiene uso (CHECK de la 0008): sumarla no cambia nada.
        return AiUsageTotals(
            consumed=TokenCount(
                input_tokens=int(input_tokens),
                output_tokens=int(output_tokens),
                cache_creation_input_tokens=int(cache_creation),
                cache_read_input_tokens=int(cache_read),
            ),
            reserved=int(reserved),
        )

    async def global_totals_since(
        self, start: datetime, *, pending_since: datetime
    ) -> AiUsageTotals:
        row = (
            await self._session.execute(
                _GLOBAL_USAGE, {"period_start": start, "pending_since": pending_since}
            )
        ).one()
        return AiUsageTotals(
            consumed=TokenCount(
                input_tokens=int(row.input_tokens),
                output_tokens=int(row.output_tokens),
                cache_creation_input_tokens=int(row.cache_creation_input_tokens),
                cache_read_input_tokens=int(row.cache_read_input_tokens),
            ),
            reserved=int(row.reserved_tokens),
        )

    async def add(self, entry: AiUsageEntry) -> None:
        self._scope.check(entry.tenant_id)
        self._session.add(
            AiUsageRow(
                id=entry.id,
                tenant_id=entry.tenant_id,
                source_document_id=entry.source_document_id,
                agent_run_id=entry.agent_run_id,
                route=entry.route.value,
                status=AiUsageStatus.PENDING.value,
                model=None,
                reserved_tokens=entry.reserved_tokens,
                input_tokens=0,
                output_tokens=0,
                cache_creation_input_tokens=0,
                cache_read_input_tokens=0,
                started_at=entry.started_at,
                finished_at=None,
            )
        )
        await self._session.flush()

    async def settle(
        self,
        entry_id: UUID,
        *,
        status: AiUsageStatus,
        model: str | None,
        tokens: TokenCount,
        finished_at: datetime,
    ) -> None:
        await self._session.execute(
            update(AiUsageRow)
            .where(
                AiUsageRow.tenant_id == self._scope.tenant_id,
                AiUsageRow.id == entry_id,
                AiUsageRow.status == AiUsageStatus.PENDING.value,
            )
            .values(
                status=status.value,
                model=model,
                input_tokens=tokens.input_tokens,
                output_tokens=tokens.output_tokens,
                cache_creation_input_tokens=tokens.cache_creation_input_tokens,
                cache_read_input_tokens=tokens.cache_read_input_tokens,
                finished_at=finished_at,
            )
            .execution_options(synchronize_session=False)
        )
