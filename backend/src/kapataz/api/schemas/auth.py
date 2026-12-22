"""Esquemas de la API de cuentas. No exponen entidades del dominio (ADR-002)."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from kapataz.domain.accounts.email_address import MAX_EMAIL_LENGTH
from kapataz.domain.accounts.password_policy import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH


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


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(max_length=MAX_EMAIL_LENGTH, json_schema_extra={"format": "email"})
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)


SpaceValue = Literal["own", "demo"]


class SpaceRequest(BaseModel):
    """Solo el espacio: ningún endpoint acepta el id de una cuenta (S3-09)."""

    model_config = ConfigDict(extra="forbid")

    space: SpaceValue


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
