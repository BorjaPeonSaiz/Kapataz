"""Lo que ve el superadministrador: gasto, cuentas y cambios, sin datos de negocio (RF-SA-05)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.platform import (
    AccountUsage,
    AllowedEmail,
    PageKey,
    PlatformChange,
)
from kapataz.application.use_cases.platform.access import AuthenticatedAdmin
from kapataz.domain.accounts.model import TenantId, TenantKind
from kapataz.domain.ai_usage.model import (
    MonthlyTokenLimit,
    TokenCount,
    usage_month_start,
)
from kapataz.domain.clock import Clock
from kapataz.domain.platform.settings import PlatformSettings
from kapataz.domain.spain_time import SPAIN_TIMEZONE

PAGE_SIZE = 50


@dataclass(frozen=True, slots=True)
class Cost:
    """Lo gastado en el mes. ``unpriced``: modelos sin precio, que no están en ``dollars``."""

    tokens: int
    dollars: Decimal
    percent_used: int
    unpriced: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PlatformOverview:
    month: datetime
    cost: Cost
    accounts: Mapping[TenantKind, int]
    settings: PlatformSettings


@dataclass(frozen=True, slots=True)
class AccountCost:
    tenant_id: TenantId
    email: str = field(repr=False)
    kind: TenantKind
    created_at: datetime
    # El que le vale ahora, y si es suyo o el de la plataforma.
    limit_tokens: int
    has_own_limit: bool
    cost: Cost


@dataclass(frozen=True, slots=True)
class Page[T]:
    items: tuple[T, ...]
    # La última fila, si hay más.
    next: PageKey | None


def month_cost(
    usage: Mapping[str, TokenCount], limit: MonthlyTokenLimit, settings: PlatformSettings
) -> Cost:
    """El coste con el precio de cada modelo, y el porcentaje con la unidad del límite."""
    prices = settings.prices
    total = TokenCount()
    dollars = Decimal(0)
    for model, tokens in usage.items():
        total += tokens
        if model in prices:
            dollars += prices[model].cost(tokens)
    consumed = total.weighted(settings.limits().weights)
    return Cost(
        tokens=consumed,
        dollars=dollars,
        percent_used=limit.percent_used(consumed),
        unpriced=tuple(sorted(model for model in usage if model not in prices)),
    )


class ViewPlatform:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def overview(self, admin: AuthenticatedAdmin) -> PlatformOverview:
        month = self._month()
        async with self._uow_factory() as uow:
            queries = uow.platform.queries_of(admin.author.session_hash)
            settings = await uow.platform.settings()
            usage = await queries.month_usage(month)
            counts = await queries.account_counts()
        cost = month_cost(usage, MonthlyTokenLimit(settings.global_token_limit), settings)
        return PlatformOverview(month=month, cost=cost, accounts=counts, settings=settings)

    async def settings(self) -> PlatformSettings:
        async with self._uow_factory() as uow:
            return await uow.platform.settings()

    async def accounts(
        self, admin: AuthenticatedAdmin, *, search: str | None, after: PageKey | None
    ) -> Page[AccountCost]:
        async with self._uow_factory() as uow:
            settings = await uow.platform.settings()
            queries = uow.platform.queries_of(admin.author.session_hash)
            found = await queries.accounts(
                self._month(), search=search or None, after=after, limit=PAGE_SIZE + 1
            )
        accounts = [_with_cost(account, settings) for account in found]
        return _page(accounts, [(a.created_at, a.tenant_id) for a in accounts])

    async def changes(
        self, admin: AuthenticatedAdmin, *, after: PageKey | None
    ) -> Page[PlatformChange]:
        async with self._uow_factory() as uow:
            queries = uow.platform.queries_of(admin.author.session_hash)
            found = await queries.changes(after=after, limit=PAGE_SIZE + 1)
        return _page(found, [(change.occurred_at, change.id) for change in found])

    async def allowed_emails(self) -> tuple[AllowedEmail, ...]:
        async with self._uow_factory() as uow:
            return await uow.platform.allowed_emails()

    def _month(self) -> datetime:
        return usage_month_start(self._clock.now(), SPAIN_TIMEZONE)


def _with_cost(account: AccountUsage, settings: PlatformSettings) -> AccountCost:
    limit = settings.limits(account.token_limit).account
    return AccountCost(
        tenant_id=account.tenant_id,
        email=account.email,
        kind=account.kind,
        created_at=account.created_at,
        limit_tokens=limit.tokens,
        has_own_limit=account.token_limit is not None,
        cost=month_cost(account.usage, limit, settings),
    )


def _page[T](found: Sequence[T], keys: Sequence[tuple[datetime, UUID]]) -> Page[T]:
    items = tuple(found[:PAGE_SIZE])
    has_more = len(found) > PAGE_SIZE
    return Page(items, PageKey(*keys[len(items) - 1]) if has_more else None)
