"""Esquema de ``GET /api/usage`` (RF-UC-01, ADR-028)."""

from datetime import datetime

from pydantic import BaseModel, Field


class UsageOut(BaseModel):
    """El uso de IA del mes: el de la cuenta y su demostración, que comparten límite."""

    percent_used: int = Field(
        ge=0, description="Porcentaje del límite, redondeado hacia abajo; puede pasar de 100."
    )
    near_limit: bool = Field(description="Llega al 80 % del límite (alcanzado o no).")
    limit_reached: bool
    period_end: datetime = Field(description="Cuándo se renueva el límite (excluido).")
    used_tokens: int = Field(
        ge=0, description="Lo consumido, en la unidad del límite: tokens de entrada equivalentes."
    )
    limit_tokens: int = Field(gt=0)
