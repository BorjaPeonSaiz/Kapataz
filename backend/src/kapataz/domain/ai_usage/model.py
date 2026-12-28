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

from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from typing import Final, Self

from kapataz.domain.errors import DomainError

# Aviso previo al límite (ADR-028, «Avisos previos»; Borja, 08/12/2026): el
# chat avisa cuando lo consumido en el mes llega a este porcentaje del límite.
USAGE_WARNING_PERCENT: Final = 80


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

    def __add__(self, other: "TokenCount") -> "TokenCount":
        """La suma partida a partida: el uso de varias peticiones o de varias cuentas."""
        return TokenCount(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cache_creation_input_tokens=(
                self.cache_creation_input_tokens + other.cache_creation_input_tokens
            ),
            cache_read_input_tokens=self.cache_read_input_tokens + other.cache_read_input_tokens,
        )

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
    son los de ``claude-opus-5-6`` en la página de precios de Anthropic
    (28/12/2026): entrada 4 $/MTok (100), salida 20 $ (500), escritura de la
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


# Los precios de la API van en dólares por millón de tokens (MTok).
# Lo que cabe en la columna sin pasarse, y muy por encima de cualquier límite real.
MAX_TOKEN_LIMIT: Final = 10**15
_TOKENS_PER_PRICE: Final = 1_000_000
_MAX_PRICE: Final = Decimal(10_000)
_PRICE_DECIMALS: Final = -4


@dataclass(frozen=True, slots=True)
class ModelPrices:
    """Precios de un modelo, en dólares por millón de tokens (RF-SA-02, RF-SA-03, ADR-005).

    Los escribe el superadministrador al activarlo: la API no los da.
    """

    input: Decimal
    output: Decimal
    cache_creation: Decimal
    cache_read: Decimal

    def __post_init__(self) -> None:
        for price in (self.input, self.output, self.cache_creation, self.cache_read):
            exponent = price.as_tuple().exponent
            if not price.is_finite() or not 0 < price < _MAX_PRICE:
                raise InvalidAiUsageError("El precio tiene que ser positivo y menor que 10.000 $.")
            if isinstance(exponent, int) and exponent < _PRICE_DECIMALS:
                raise InvalidAiUsageError("El precio admite como mucho 4 decimales.")

    @classmethod
    def parse(cls, *, input: str, output: str, cache_creation: str, cache_read: str) -> Self:  # noqa: A002 - los nombres de la API
        try:
            return cls(
                input=Decimal(input),
                output=Decimal(output),
                cache_creation=Decimal(cache_creation),
                cache_read=Decimal(cache_read),
            )
        except InvalidOperation:
            raise InvalidAiUsageError("El precio no es un número.") from None

    def weights(self) -> "CostWeights":
        """Lo que pesa cada partida respecto a la entrada (ADR-028), hacia arriba."""

        def hundredths(price: Decimal) -> int:
            return int((price * 100 / self.input).to_integral_value(ROUND_CEILING))

        return CostWeights(
            input=100,
            output=hundredths(self.output),
            cache_creation=hundredths(self.cache_creation),
            cache_read=hundredths(self.cache_read),
        )

    def cost(self, tokens: TokenCount) -> Decimal:
        """Dólares, sin redondear."""
        total = (
            tokens.input_tokens * self.input
            + tokens.output_tokens * self.output
            + tokens.cache_creation_input_tokens * self.cache_creation
            + tokens.cache_read_input_tokens * self.cache_read
        )
        return total / _TOKENS_PER_PRICE


@dataclass(frozen=True, slots=True)
class MonthlyTokenLimit:
    """Límite mensual de uso de IA de una cuenta, en tokens (RF-UC-01)."""

    tokens: int

    def __post_init__(self) -> None:
        if not 0 < self.tokens <= MAX_TOKEN_LIMIT:
            msg = f"El límite mensual de IA tiene que estar entre 1 y {MAX_TOKEN_LIMIT}."
            raise InvalidAiUsageError(msg)

    def admits(self, *, consumed: int, reserved: int) -> bool:
        """Si cabe otra petición: lo consumido más lo reservado aún no llega al límite.

        La petición que entra puede pasarse del límite al terminar: se sabe
        cuánto ha costado cuando responde (ADR-028, «Petición en curso»).
        """
        return consumed + reserved < self.tokens

    def percent_used(self, consumed: int) -> int:
        """Porcentaje del límite consumido, redondeado hacia abajo.

        Puede pasar de 100: la petición que entra con margen puede acabar por
        encima del límite (``admits``).
        """
        return max(consumed, 0) * 100 // self.tokens

    def near(self, consumed: int) -> bool:
        """Si lo consumido llega al aviso previo (``USAGE_WARNING_PERCENT``), alcanzado o no."""
        return max(consumed, 0) * 100 >= self.tokens * USAGE_WARNING_PERCENT

    def reached(self, consumed: int) -> bool:
        """Si lo consumido ya no deja margen: sin peticiones en curso, no cabría otra."""
        return not self.admits(consumed=consumed, reserved=0)


@dataclass(frozen=True, slots=True)
class AiLimits:
    """Lo que vale ahora para una cuenta: los fija el superadministrador (RF-SA-03, ADR-028).

    ``platform`` es el tope de toda la plataforma en el mes, en la misma unidad.
    ``None`` solo en pruebas y en el arnés de evaluación: la app siempre lo tiene.
    """

    account: MonthlyTokenLimit
    platform: MonthlyTokenLimit | None = None
    weights: CostWeights = field(default_factory=CostWeights)

    @classmethod
    def of(
        cls, *, own: int | None, default: int, platform: int, prices: ModelPrices | None
    ) -> "AiLimits":
        """``own``: el límite propio de la cuenta, si tiene. ``prices``: los del modelo en uso."""
        return cls(
            account=MonthlyTokenLimit(default if own is None else own),
            platform=MonthlyTokenLimit(platform),
            weights=CostWeights() if prices is None else prices.weights(),
        )


def usage_month_start(now: datetime, zone: tzinfo) -> datetime:
    """Inicio del mes natural de ``now`` en la zona ``zone``: el día 1 a las 00:00."""
    if now.tzinfo is None:
        raise InvalidAiUsageError("La hora del uso de IA debe llevar zona horaria.")
    local = now.astimezone(zone)
    return local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def usage_month_end(now: datetime, zone: tzinfo) -> datetime:
    """Final del mes natural de ``now`` en ``zone``, excluido: el día 1 siguiente a las 00:00.

    Es cuando se renueva el límite (``usage_month_start`` del mes siguiente).
    """
    start = usage_month_start(now, zone)
    if start.month == 12:  # noqa: PLR2004 - diciembre
        return start.replace(year=start.year + 1, month=1)
    return start.replace(month=start.month + 1)
