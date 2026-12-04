"""Tokens de una petición a Claude, el límite mensual de la cuenta y su periodo (ADR-028).

ADR-028 está propuesto y deja para el Bloque 6, con el coste medido, la unidad
del límite, sus valores, el inicio del mes, el coste del caché y el límite de
las cuentas de cortesía y de demostración. Hasta entonces, lo provisional y
fácil de cambiar:

- **Unidad: tokens de entrada equivalentes** (Bloque 6, Borja, 04/12/2026:
  límite por coste ponderado). Cada partida cuenta según su precio respecto a
  la entrada (``CostWeights``): la salida, cinco veces; la escritura de la
  caché, 1,25; su lectura, 0,05. La ingesta cuenta contra el mismo límite.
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
        """Todo lo procesado, caché incluido, sin ponderar: el volumen de la petición."""
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_creation_input_tokens
            + self.cache_read_input_tokens
        )

    def weighted(self, weights: "CostWeights") -> int:
        """Lo que cuenta contra el límite: el coste en tokens de entrada equivalentes."""
        return weights.cost(
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            cache_creation_input_tokens=self.cache_creation_input_tokens,
            cache_read_input_tokens=self.cache_read_input_tokens,
        )


@dataclass(frozen=True, slots=True)
class CostWeights:
    """Precio de cada partida respecto a un token de entrada, en centésimas (Bloque 6).

    El límite se cuenta en **tokens de entrada equivalentes** (Borja,
    04/12/2026: «límite por coste ponderado»): una petición cuesta lo que
    costarían sus tokens si todos fueran de entrada. Los pesos por defecto
    son los de ``claude-opus-5-5`` en la página de precios de Anthropic
    (04/12/2026): entrada 4 $/MTok (100), salida 20 $ (500), escritura de la
    caché de 5 minutos 5 $ (125) y lectura de la caché 0,20 $ (5). Enteros
    para no usar ``float`` y redondeo hacia arriba.
    """

    input: int = 100
    output: int = 500
    cache_creation: int = 125
    cache_read: int = 5

    def __post_init__(self) -> None:
        if min(self.input, self.output, self.cache_creation, self.cache_read) < 0:
            raise InvalidAiUsageError("Los pesos del coste no pueden ser negativos.")
        if self.input <= 0:
            raise InvalidAiUsageError("El peso de la entrada es la unidad: tiene que ser positivo.")

    def cost(
        self,
        *,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cache_creation_input_tokens: int = 0,
        cache_read_input_tokens: int = 0,
    ) -> int:
        """Tokens de entrada equivalentes, redondeados hacia arriba."""
        hundredths = (
            input_tokens * self.input
            + output_tokens * self.output
            + cache_creation_input_tokens * self.cache_creation
            + cache_read_input_tokens * self.cache_read
        )
        return -(-hundredths // self.input)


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
