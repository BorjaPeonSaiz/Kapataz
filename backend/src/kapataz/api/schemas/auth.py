"""Esquemas de la API de cuentas. No exponen entidades del dominio (ADR-002)."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from kapataz.domain.accounts.email_address import MAX_EMAIL_LENGTH
from kapataz.domain.accounts.password_policy import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH


class RegistrationOut(BaseModel):
    open: bool = Field(
        description="Cerrado (RN-13), solo reciben el enlace los emails habilitados."
    )


class SupportOut(BaseModel):
    email: str | None = Field(description="Nula si aún no se ha puesto ninguna.")


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(max_length=MAX_EMAIL_LENGTH, json_schema_extra={"format": "email"})
    # El mínimo se documenta en el contrato pero lo comprueba el dominio, que
    # responde con el tipo propio /problemas/contrasena-debil.
    password: str = Field(
        max_length=MAX_PASSWORD_LENGTH,
        json_schema_extra={"minLength": MIN_PASSWORD_LENGTH},
    )


class VerifyEmailRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=256)
    password: str = Field(
        min_length=1, max_length=MAX_PASSWORD_LENGTH, description="La que se puso al registrarse."
    )


class PasswordResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(max_length=MAX_EMAIL_LENGTH, json_schema_extra={"format": "email"})


class ResetPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=256)
    # El mínimo, como en el registro: lo comprueba el dominio.
    new_password: str = Field(
        max_length=MAX_PASSWORD_LENGTH, json_schema_extra={"minLength": MIN_PASSWORD_LENGTH}
    )


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)
    new_password: str = Field(
        max_length=MAX_PASSWORD_LENGTH, json_schema_extra={"minLength": MIN_PASSWORD_LENGTH}
    )


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(max_length=MAX_EMAIL_LENGTH, json_schema_extra={"format": "email"})
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)


SpaceValue = Literal["own", "demo"]


class SpaceRequest(BaseModel):
    """Solo el espacio: ningún endpoint acepta el id de una cuenta (S3-09)."""

    model_config = ConfigDict(extra="forbid")

    space: SpaceValue


DemoTradeValue = Literal["electricista", "albanil"]


class DemoLoadRequest(BaseModel):
    """De qué oficio son los datos de ejemplo. La cuenta es la de la sesión (S3-R-03)."""

    model_config = ConfigDict(extra="forbid")

    trade: DemoTradeValue


# La versión vigente del aviso, como literal: la SPA no compila si su texto es de otra.
AiNoticeVersionValue = Literal["2026-12-30"]


class AiNoticeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str = Field(
        min_length=1, max_length=32, description="La del texto que ha visto el usuario."
    )


class AiNoticeOut(BaseModel):
    """El aviso de IA de `docs/11` §4.1: el vigente y el que aceptó el usuario."""

    version: AiNoticeVersionValue = Field(description="La vigente.")
    pending: bool = Field(
        description="Falta aceptar la vigente: hasta entonces, el chat, el dictado y la subida "
        "de documentos responden 403 `/problemas/aviso-de-ia-pendiente`."
    )
    accepted_version: str | None
    accepted_at: datetime | None


class MeResponse(BaseModel):
    user_id: UUID
    email: str
    tenant_id: UUID = Field(description="Cuenta en la que trabaja la sesión.")
    space: SpaceValue = Field(description="`demo` dentro del espacio de demostración.")
    demo_available: bool = Field(description="Si la cuenta tiene datos de ejemplo cargados.")
    can_issue: bool = Field(
        description="Si en este espacio se pueden emitir facturas. El servidor lo comprueba "
        "también al emitir (ADR-012)."
    )
    ai_notice: AiNoticeOut
