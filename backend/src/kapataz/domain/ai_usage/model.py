"""Tokens de una petición a Claude, el límite mensual de la cuenta y su periodo (ADR-028).

ADR-028 está propuesto y deja para el Bloque 6, con el coste medido, la unidad
del límite, sus valores, el inicio del mes, el coste del caché y el límite de
las cuentas de cortesía y de demostración. Hasta entonces, lo provisional y
fácil de cambiar:

- **Unidad: tokens.** Cuenta todo lo que procesa la API: entrada, salida y las
  dos partidas del caché (``counted``). No pondera el precio de cada una.
- **Periodo: mes natural en la hora de España**, porque aún no hay
  suscripciones (Bloque 10) y es el mes que ve el usuario.
- **Una petición entra si queda margen:** lo consumido en el mes más lo
  reservado por las peticiones en curso de la cuenta no llega al límite. Una
  petición en curso reserva su entrada estimada y su tope de salida
  (``application.ai_usage.metering``), así que dos tareas de la misma cuenta
  cerca del límite no pasan las dos.
"""

from dataclasses import dataclass
from datetime import datetime, tzinfo

from kapataz.domain.errors import DomainError


class InvalidAiUsageError(DomainError):
    slug = "uso-de-ia-no-valido"


@dataclass(frozen=True, slots=True)
class TokenCount:
    """Tokens que informa la API de una petición (ADR-028, «Contabilidad por petición»)."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0

    def __post_init__(self) -> None:
        if (
            min(
                self.input_tokens,
                self.output_tokens,
                self.cache_creation_input_tokens,
                self.cache_read_input_tokens,
            )
            < 0
        ):
            raise InvalidAiUsageError("Los tokens de una petición no pueden ser negativos.")

    @property
    def counted(self) -> int:
        """Lo que cuenta contra el límite: todo lo procesado, caché incluido (provisional)."""
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_creation_input_tokens
            + self.cache_read_input_tokens
        )


@dataclass(frozen=True, slots=True)
class MonthlyTokenLimit:
    """Límite mensual de uso de IA de una cuenta, en tokens (RF-UC-01)."""

    tokens: int

    def __post_init__(self) -> None:
        if self.tokens <= 0:
            raise InvalidAiUsageError("El límite mensual de IA tiene que ser positivo.")

    def admits(self, *, consumed: int, reserved: int) -> bool:
        """Si cabe otra petición: lo consumido más lo reservado aún no llega al límite.

        La petición que entra puede pasarse del límite al terminar: se sabe
        cuánto ha costado cuando responde (ADR-028, «Petición en curso»).
        """
        return consumed + reserved < self.tokens


def usage_month_start(now: datetime, zone: tzinfo) -> datetime:
    """Inicio del mes natural de ``now`` en la zona ``zone``: el día 1 a las 00:00."""
    if now.tzinfo is None:
        raise InvalidAiUsageError("La hora del uso de IA debe llevar zona horaria.")
    local = now.astimezone(zone)
    return local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
