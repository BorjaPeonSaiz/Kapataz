"""Los ajustes de la plataforma (RF-SA-02, RF-SA-03, RF-SA-07, RF-SA-08, ADR-031)."""

import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final

from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.errors import InvalidEmailError
from kapataz.domain.ai_usage.model import MAX_TOKEN_LIMIT, AiLimits, ModelPrices
from kapataz.domain.platform.errors import InvalidPlatformSettingError

# Ninguno baja de una semana (ADR-039). El máximo solo corta un error al teclear.
MIN_DEADLINE_DAYS: Final = 7
MAX_DEADLINE_DAYS: Final = 365

_MODEL_NAME = re.compile(r"[a-z0-9][a-z0-9.-]{0,99}")
_WHOLE_NUMBER = re.compile(r"[0-9]{1,16}")


class PlatformSetting(StrEnum):
    """Los que se cambian de uno en uno. Los valores son las columnas de ``platform_settings``."""

    CLAUDE_MODEL = "claude_model"
    EFFORT_CHAT = "effort_chat"
    EFFORT_CLASSIFICATION = "effort_classification"
    EFFORT_EXTRACTION = "effort_extraction"
    ACCOUNT_TOKEN_LIMIT = "ai_account_token_limit"  # noqa: S105 - es un ajuste, no un secreto
    GLOBAL_TOKEN_LIMIT = "ai_global_token_limit"  # noqa: S105 - es un ajuste, no un secreto
    GRACE_DAYS = "grace_days"
    READ_ONLY_DAYS = "read_only_days"
    REGISTRATION_OPEN = "registration_open"
    SUPPORT_EMAIL = "support_email"


EFFORT_SETTINGS: Final = frozenset(
    {
        PlatformSetting.EFFORT_CHAT,
        PlatformSetting.EFFORT_CLASSIFICATION,
        PlatformSetting.EFFORT_EXTRACTION,
    }
)
# Los de ``Effort`` (``application/ports/structured_llm.py``); una prueba los compara.
EFFORT_LEVELS: Final = ("low", "medium", "high", "xhigh", "max")
_TOKEN_LIMITS: Final = frozenset(
    {PlatformSetting.ACCOUNT_TOKEN_LIMIT, PlatformSetting.GLOBAL_TOKEN_LIMIT}
)
_DEADLINES: Final = frozenset({PlatformSetting.GRACE_DAYS, PlatformSetting.READ_ONLY_DAYS})


@dataclass(frozen=True, slots=True)
class KnownModel:
    """Un modelo que alguien activó, con sus precios. Al volver al anterior deja de estar
    permitido, pero sus precios siguen valiendo para lo que gastó."""

    name: str
    prices: ModelPrices
    is_allowed: bool


@dataclass(frozen=True, slots=True)
class PlatformSettings:
    claude_model: str | None = None
    previous_claude_model: str | None = None
    effort_chat: str | None = None
    effort_classification: str | None = None
    effort_extraction: str | None = None
    models: tuple[KnownModel, ...] = ()
    # Lo que vio la última comprobación diaria (ADR-005).
    newest_opus: str | None = None
    newest_opus_released_at: datetime | None = None
    models_checked_at: datetime | None = None
    account_token_limit: int = 2_000_000
    global_token_limit: int = 25_000_000
    grace_days: int = 14
    read_only_days: int = 90
    registration_open: bool = False
    support_email: str | None = None

    @property
    def opus_to_review(self) -> str | None:
        """El Opus más nuevo, si no es el que se usa. Solo es un aviso: nunca se activa solo."""
        return self.newest_opus if self.newest_opus != self.claude_model else None

    @property
    def prices(self) -> dict[str, ModelPrices]:
        return {model.name: model.prices for model in self.models}

    def limits(self, own: int | None = None) -> AiLimits:
        """Los de una cuenta, con su límite propio si lo tiene."""
        return AiLimits.of(
            own=own,
            default=self.account_token_limit,
            platform=self.global_token_limit,
            prices=self.prices.get(self.claude_model or ""),
        )


def opens_registration(setting: PlatformSetting, value: str | None) -> bool:
    return setting is PlatformSetting.REGISTRATION_OPEN and value == "true"


def needs_code(setting: PlatformSetting, value: str | None) -> bool:
    """Abrir el registro, cambiar el modelo y cambiar el soporte piden otra vez el código (K22).

    Subir un límite de IA también, pero eso depende del que haya al escribirlo: lo dice la
    base de datos (``PlatformCodeRequiredError``).
    """
    return opens_registration(setting, value) or setting in {
        PlatformSetting.CLAUDE_MODEL,
        PlatformSetting.SUPPORT_EMAIL,
    }


def parse_model_name(raw: str) -> str:
    name = raw.strip()
    if _MODEL_NAME.fullmatch(name) is None:
        raise InvalidPlatformSettingError("Ese nombre de modelo no es válido.")
    return name


def parse_token_limit(raw: str) -> int:
    return _whole_number(raw, 1, MAX_TOKEN_LIMIT)


def parse_setting(setting: PlatformSetting, raw: str | None) -> str | None:
    """El valor normalizado, tal como se guarda. Vacío solo puede quedar el soporte."""
    value = (raw or "").strip()
    if setting is PlatformSetting.SUPPORT_EMAIL:
        return _support_email(value)
    if setting is PlatformSetting.CLAUDE_MODEL:
        return parse_model_name(value)
    if setting in EFFORT_SETTINGS and value in EFFORT_LEVELS:
        return value
    if setting in _TOKEN_LIMITS:
        return str(parse_token_limit(value))
    if setting in _DEADLINES:
        return str(_whole_number(value, MIN_DEADLINE_DAYS, MAX_DEADLINE_DAYS))
    if setting is PlatformSetting.REGISTRATION_OPEN and value in {"true", "false"}:
        return value
    raise InvalidPlatformSettingError("Ese valor no es válido para ese ajuste.")


def _support_email(value: str) -> str | None:
    if not value:
        return None
    try:
        return EmailAddress.parse(value).value
    except InvalidEmailError:
        raise InvalidPlatformSettingError("La dirección de soporte no es un email.") from None


def _whole_number(raw: str, minimum: int, maximum: int) -> int:
    if _WHOLE_NUMBER.fullmatch(raw) is None or not minimum <= int(raw) <= maximum:
        msg = f"Tiene que ser un número entero entre {minimum} y {maximum}."
        raise InvalidPlatformSettingError(msg)
    return int(raw)
