"""Esquemas del segundo factor y de las sesiones abiertas (RF-AC-02, RF-AC-04)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from kapataz.domain.accounts.password_policy import MAX_PASSWORD_LENGTH
from kapataz.domain.accounts.second_factor import MAX_CODE_LENGTH

_CODE = Field(
    min_length=1,
    max_length=MAX_CODE_LENGTH,
    description="El de la app, de 6 cifras, o uno de recuperación. Los espacios y los guiones "
    "no cuentan.",
)


class SecondFactorCodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = _CODE


class SecondFactorConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)
    code: str = _CODE


class SecondFactorLoginOut(BaseModel):
    recovery_codes_left: int | None = Field(
        description="Los que quedan, si se ha entrado con uno de recuperación."
    )


class SecondFactorOut(BaseModel):
    active: bool
    recovery_codes_left: int


class SecondFactorSetupOut(BaseModel):
    secret: str = Field(description="La clave para escribirla a mano, en base 32.")
    app_uri: str = Field(description="Enlace `otpauth:` que abre la app de códigos.")
    qr: list[str] = Field(
        description="El mismo enlace como código QR: una cadena por fila, con `1` en los cuadros "
        "oscuros. Sin margen."
    )


class RecoveryCodesOut(BaseModel):
    recovery_codes: list[str] = Field(description="Solo se enseñan aquí. Cada uno sirve una vez.")


class OpenSessionOut(BaseModel):
    id: UUID
    browser: str | None = Field(description="Nulo si no se reconoce.")
    system: str | None = Field(description="Nulo si no se reconoce.")
    last_seen_at: datetime = Field(description="Con un margen de cinco minutos.")
    current: bool = Field(description="Si es la de esta petición.")


class OpenSessionsOut(BaseModel):
    items: list[OpenSessionOut]
