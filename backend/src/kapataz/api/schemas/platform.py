"""Esquemas de ``/api/platform`` (RF-SA-01 a RF-SA-08, ADR-031).

Los importes van como texto decimal: son dólares, y nunca pasan por ``float``.
"""

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from kapataz.api.schemas.cursor import cursor_instant, decode_cursor, encode_cursor
from kapataz.application.ports.platform import AllowedEmail, PageKey, PlatformChange
from kapataz.application.use_cases.platform.access import AuthenticatedAdmin
from kapataz.application.use_cases.platform.overview import (
    AccountCost,
    Cost,
    Page,
    PlatformOverview,
)
from kapataz.domain.accounts.email_address import MAX_EMAIL_LENGTH
from kapataz.domain.accounts.model import TenantKind
from kapataz.domain.accounts.password_policy import MAX_PASSWORD_LENGTH
from kapataz.domain.accounts.second_factor import MAX_CODE_LENGTH
from kapataz.domain.ai_usage.model import MAX_TOKEN_LIMIT, ModelPrices
from kapataz.domain.platform.settings import (
    MAX_DEADLINE_DAYS,
    MIN_DEADLINE_DAYS,
    PlatformSettings,
)

AccountKind = Literal["standard", "courtesy"]
_CENT = Decimal("0.01")

_Code = Annotated[
    str, Field(min_length=1, max_length=MAX_CODE_LENGTH, description="El de la app, de 6 cifras.")
]
# Se valida en el dominio; aquí solo se acota lo que se lee.
_Price = Annotated[
    str, Field(pattern=r"^[0-9]{1,4}(\.[0-9]{1,4})?$", description="Dólares por millón de tokens.")
]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlatformLoginRequest(_Request):
    email: str = Field(max_length=MAX_EMAIL_LENGTH)
    password: str = Field(max_length=MAX_PASSWORD_LENGTH)
    code: str = Field(max_length=MAX_CODE_LENGTH)


class PlatformSessionOut(BaseModel):
    email: str
    expires_at: datetime = Field(description="Como mucho; antes, tras 30 minutos sin uso.")

    @classmethod
    def of(cls, admin: AuthenticatedAdmin) -> Self:
        return cls(email=admin.email, expires_at=admin.expires_at)


class ModelPricesIO(_Request):
    input: _Price
    output: _Price
    cache_creation: _Price
    cache_read: _Price

    def to_domain(self) -> ModelPrices:
        return ModelPrices.parse(**self.model_dump())

    @classmethod
    def of(cls, prices: ModelPrices) -> Self:
        return cls(
            input=format(prices.input, "f"),
            output=format(prices.output, "f"),
            cache_creation=format(prices.cache_creation, "f"),
            cache_read=format(prices.cache_read, "f"),
        )


class AllowedModelOut(BaseModel):
    name: str
    prices: ModelPricesIO


class PlatformSettingsOut(BaseModel):
    claude_model: str | None = Field(description="Nulo: no hay modelo y la IA no está disponible.")
    previous_claude_model: str | None = Field(description="Al que se puede volver.")
    allowed_models: list[AllowedModelOut]
    opus_to_review: str | None = Field(
        description="El Opus más nuevo, si no es el que se usa. Nunca se activa solo."
    )
    opus_released_at: datetime | None
    models_checked_at: datetime | None = Field(description="La última comprobación diaria.")
    effort_chat: str | None
    effort_classification: str | None
    effort_extraction: str | None
    ai_account_token_limit: int = Field(ge=1, le=MAX_TOKEN_LIMIT)
    ai_global_token_limit: int = Field(ge=1, le=MAX_TOKEN_LIMIT)
    grace_days: int = Field(ge=MIN_DEADLINE_DAYS, le=MAX_DEADLINE_DAYS)
    read_only_days: int = Field(ge=MIN_DEADLINE_DAYS, le=MAX_DEADLINE_DAYS)
    registration_open: bool
    support_email: str | None

    @classmethod
    def of(cls, settings: PlatformSettings) -> Self:
        to_review = settings.opus_to_review
        return cls(
            claude_model=settings.claude_model,
            previous_claude_model=settings.previous_claude_model,
            allowed_models=[
                AllowedModelOut(name=model.name, prices=ModelPricesIO.of(model.prices))
                for model in settings.models
                if model.is_allowed
            ],
            opus_to_review=to_review,
            opus_released_at=None if to_review is None else settings.newest_opus_released_at,
            models_checked_at=settings.models_checked_at,
            effort_chat=settings.effort_chat,
            effort_classification=settings.effort_classification,
            effort_extraction=settings.effort_extraction,
            ai_account_token_limit=settings.account_token_limit,
            ai_global_token_limit=settings.global_token_limit,
            grace_days=settings.grace_days,
            read_only_days=settings.read_only_days,
            registration_open=settings.registration_open,
            support_email=settings.support_email,
        )


class ChangeSettingRequest(_Request):
    value: str | None = Field(
        max_length=MAX_EMAIL_LENGTH,
        description="Como texto. Nulo solo vale para quitar la dirección de soporte.",
    )
    code: _Code | None = Field(
        default=None,
        description=(
            "Obligatorio al abrir el registro, cambiar el modelo, cambiar el soporte o subir un "
            "límite de IA."
        ),
    )
    legal_closed: bool = Field(
        default=False,
        description="Al abrir el registro: no queda ningún pendiente legal (RN-13).",
    )


class ActivateModelRequest(_Request):
    name: str = Field(min_length=1, max_length=100)
    prices: ModelPricesIO
    reviewed: bool = Field(description="Se han mirado su retención de datos y sus cambios.")
    code: _Code


class RevertModelRequest(_Request):
    code: _Code


class CostOut(BaseModel):
    tokens: int = Field(ge=0, description="Tokens de entrada equivalentes, la unidad del límite.")
    dollars: str = Field(description="Decimal como texto, con 2 decimales.")
    percent_used: int = Field(ge=0)
    models_without_price: list[str] = Field(description="Su gasto no está en `dollars`.")

    @classmethod
    def of(cls, cost: Cost) -> Self:
        return cls(
            tokens=cost.tokens,
            dollars=str(cost.dollars.quantize(_CENT, ROUND_HALF_UP)),
            percent_used=cost.percent_used,
            models_without_price=list(cost.unpriced),
        )


class PlatformOverviewOut(BaseModel):
    month_start: datetime
    cost: CostOut
    standard_accounts: int = Field(ge=0)
    courtesy_accounts: int = Field(ge=0)
    registration_open: bool
    opus_to_review: str | None

    @classmethod
    def of(cls, overview: PlatformOverview) -> Self:
        return cls(
            month_start=overview.month,
            cost=CostOut.of(overview.cost),
            standard_accounts=overview.accounts.get(TenantKind.STANDARD, 0),
            courtesy_accounts=overview.accounts.get(TenantKind.COURTESY, 0),
            registration_open=overview.settings.registration_open,
            opus_to_review=overview.settings.opus_to_review,
        )


class PlatformAccountOut(BaseModel):
    id: UUID
    email: str
    kind: AccountKind
    created_at: datetime
    limit_tokens: int = Field(ge=1)
    has_own_limit: bool
    cost: CostOut

    @classmethod
    def of(cls, account: AccountCost) -> Self:
        return cls(
            id=account.tenant_id,
            email=account.email,
            kind="courtesy" if account.kind is TenantKind.COURTESY else "standard",
            created_at=account.created_at,
            limit_tokens=account.limit_tokens,
            has_own_limit=account.has_own_limit,
            cost=CostOut.of(account.cost),
        )


class PlatformAccountsOut(BaseModel):
    items: list[PlatformAccountOut]
    next_cursor: str | None

    @classmethod
    def of(cls, page: Page[AccountCost]) -> Self:
        return cls(
            items=[PlatformAccountOut.of(account) for account in page.items],
            next_cursor=cursor_text(page.next),
        )


class ChangeAccountLimitRequest(_Request):
    tokens: int | None = Field(
        ge=1, le=MAX_TOKEN_LIMIT, description="Nulo: el de la plataforma.", strict=True
    )
    code: _Code | None = Field(default=None, description="Obligatorio al subir el límite.")


class CreateCourtesyAccountRequest(_Request):
    email: str = Field(max_length=MAX_EMAIL_LENGTH)
    password: str = Field(max_length=MAX_PASSWORD_LENGTH)
    code: _Code


class CreatedOut(BaseModel):
    id: UUID


class AllowEmailRequest(_Request):
    email: str = Field(max_length=MAX_EMAIL_LENGTH)


class AllowedEmailOut(BaseModel):
    id: UUID
    email: str
    created_at: datetime


class AllowedEmailsOut(BaseModel):
    items: list[AllowedEmailOut]

    @classmethod
    def of(cls, emails: tuple[AllowedEmail, ...]) -> Self:
        return cls(
            items=[
                AllowedEmailOut(id=item.id, email=item.email, created_at=item.created_at)
                for item in emails
            ]
        )


class PlatformChangeOut(BaseModel):
    id: UUID
    occurred_at: datetime
    action: str
    admin_email: str | None = Field(description="Nulo si se hizo desde el servidor.")
    setting: str | None
    subject_id: UUID | None = Field(description="La cuenta o el email habilitado, por su id.")
    old_value: str | None
    new_value: str | None


class PlatformChangesOut(BaseModel):
    items: list[PlatformChangeOut]
    next_cursor: str | None

    @classmethod
    def of(cls, page: Page[PlatformChange]) -> Self:
        return cls(
            items=[
                PlatformChangeOut(
                    id=change.id,
                    occurred_at=change.occurred_at,
                    action=change.action,
                    admin_email=change.admin_email,
                    setting=change.setting,
                    subject_id=change.subject_id,
                    old_value=change.old_value,
                    new_value=change.new_value,
                )
                for change in page.items
            ],
            next_cursor=cursor_text(page.next),
        )


def cursor_text(key: PageKey | None) -> str | None:
    return None if key is None else encode_cursor(key.at.isoformat(), str(key.id))


def cursor_in(text: str | None) -> PageKey | None:
    def build(parts: list[str]) -> PageKey:
        at, row_id = parts
        return PageKey(cursor_instant(at), UUID(row_id))

    return None if text is None else decode_cursor(text, build)
