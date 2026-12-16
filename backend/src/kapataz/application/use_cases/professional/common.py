"""Lo que la pantalla «Mis datos» necesita además de los datos guardados."""

from dataclasses import dataclass, field

from kapataz.application.ports.persistence import UnitOfWork
from kapataz.domain.billing.numbering import DocumentNumber, Series, free_series, next_number
from kapataz.domain.settings.professional import Professional


@dataclass(frozen=True, slots=True, kw_only=True)
class SeriesClash:
    """La serie parece la de las facturas importadas de este año (D4).

    ``example`` es un número impreso del histórico; ``proposed``, una serie
    libre, o None si no queda ninguna de las que se proponen.
    """

    example: str = field(repr=False)
    proposed: Series | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ProfessionalView:
    """Los datos, qué no se puede cambiar y por qué, y el número que tocaría."""

    # None mientras el profesional no ha dado ningún dato.
    professional: Professional | None
    tax_id_locked: bool
    series_locked: bool
    next_number: DocumentNumber
    clash: SeriesClash | None


async def professional_view(
    uow: UnitOfWork, professional: Professional | None, year: int
) -> ProfessionalView:
    series = Series.invoices() if professional is None else professional.invoice_series
    counter = await uow.series_counters.get(series, year)
    printed = await uow.billing_queries.printed_invoice_numbers(year)
    example = next((number for number in printed if series.clashes_with(number)), None)
    return ProfessionalView(
        professional=professional,
        tax_id_locked=await uow.invoices.has_issued(),
        series_locked=counter.last_number is not None,
        next_number=next_number(series, year, counter.last_number),
        clash=(
            None if example is None else SeriesClash(example=example, proposed=free_series(printed))
        ),
    )
