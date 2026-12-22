"""El mismo concepto y las sugerencias del catálogo desde el histórico (ADR-023, RF-CF-02, D9)."""

import random
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.money import Money
from kapataz.domain.catalog.concepts import (
    ConceptLine,
    DismissedSuggestion,
    FrequentConcept,
    concept_key,
    find_concept,
    frequent_concepts,
    same_concept,
)
from kapataz.domain.catalog.model import (
    CatalogItem,
    CatalogItemId,
    CatalogItemOrigin,
    InvalidCatalogItemError,
)
from kapataz.domain.catalog.price_proposal import PricePoint, PricePointOrigin

pytestmark = pytest.mark.req("RF-CF-02")

TODAY = date(2026, 12, 10)
NOW = datetime(2026, 12, 10, 9, tzinfo=UTC)


def line(
    description: str, price: str = "45.00", *, unit: str | None = None, days_ago: int = 0
) -> ConceptLine:
    return ConceptLine(
        description=description,
        point=PricePoint(
            unit_price=Money(Decimal(price)),
            unit=unit,
            on=TODAY - timedelta(days=days_ago),
            origin=PricePointOrigin.HISTORICAL_INVOICE,
        ),
    )


def item(concept: str, unit: str = "ud", *, archived: bool = False) -> CatalogItem:
    return CatalogItem(
        id=CatalogItemId(uuid4()),
        tenant_id=TenantId(uuid4()),
        concept=concept,
        unit=unit,
        reference_price=Money(Decimal("45.00")),
        origin=CatalogItemOrigin.MANUAL,
        is_material=False,
        created_at=NOW,
        archived_at=NOW if archived else None,
    )


def frequent(
    lines: list[ConceptLine], catalog: tuple[CatalogItem, ...] = ()
) -> list[tuple[str, str | None, int]]:
    found = frequent_concepts(lines, today=TODAY, catalog=catalog, limit=20)
    return [(entry.concept, entry.unit, entry.line_count) for entry in found]


# ------------------------------------------------------------------ el mismo concepto


@pytest.mark.req("RN-07")
@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("Punto de luz", "punto de luz"),
        ("Instalación de enchufe", "instalacion  de   enchufe"),
        ("Punto de luz.", " Punto de luz "),
        ("Alicatado:", "ALICATADO"),
    ],
)
def test_el_mismo_concepto_sin_mayusculas_tildes_espacios_ni_punto_final(first, second):
    assert same_concept(first, second)


@pytest.mark.req("RN-07")
def test_conceptos_distintos_no_se_juntan():
    assert not same_concept("Punto de luz", "Punto de luz conmutado")
    assert concept_key("Toma 25 A.") == "toma 25 a"


# ------------------------------------------------------------------ frecuentes


def test_se_sugiere_lo_que_se_repite_tres_veces_y_no_dos():
    lines = [
        *(line("Punto de luz", unit="ud", days_ago=day) for day in range(3)),
        *(line("Bajante", unit="m", days_ago=day) for day in range(2)),
    ]
    assert frequent(lines) == [("Punto de luz", "ud", 3)]


def test_el_concepto_y_la_unidad_son_los_de_la_linea_mas_reciente():
    lines = [
        line("punto de luz", unit="Ud.", days_ago=5),
        line("Punto  de luz", unit="uds", days_ago=3),
        line("Punto de luz", unit="ud", days_ago=1),
    ]
    assert frequent(lines) == [("Punto de luz", "ud", 3)]


def test_fuera_de_la_ventana_de_36_meses_no_cuenta():
    lines = [line("Punto de luz", unit="ud", days_ago=day) for day in (0, 1, 3 * 366)]
    assert frequent(lines) == []


def test_lo_que_ya_esta_en_el_catalogo_no_se_sugiere_aunque_este_archivado():
    lines = [
        *(line("Punto de luz", unit="ud", days_ago=day) for day in range(3)),
        *(line("Alicatado", unit="m2", days_ago=day) for day in range(3)),
        *(line("Rejuntado", unit="m2", days_ago=day) for day in range(3)),
    ]
    catalog = (item("PUNTO DE LUZ", "Uds."), item("Alicatado", "m2", archived=True))
    assert frequent(lines, catalog) == [("Rejuntado", "m2", 3)]


def test_el_mismo_concepto_con_otra_unidad_si_se_sugiere():
    lines = [line("Alicatado", unit="ud", days_ago=day) for day in range(3)]
    assert frequent(lines, (item("Alicatado", "m2"),)) == [("Alicatado", "ud", 3)]


def test_una_linea_sin_unidad_cuenta_para_cada_unidad_del_concepto():
    lines = [
        line("Alicatado", unit="m2", days_ago=1),
        line("Alicatado", unit="m2", days_ago=2),
        line("Alicatado", days_ago=3),
        line("Alicatado", unit="ud", days_ago=4),
    ]
    # m2: dos con unidad y una sin ella; ud: una y la que no la trae, no llega.
    assert frequent(lines) == [("Alicatado", "m2", 3)]


def test_sin_ninguna_unidad_se_sugiere_sin_unidad():
    # Las facturas emitidas no guardan la unidad: la elige el usuario al aceptar.
    lines = [line("Revisión de caldera", days_ago=day) for day in range(4)]
    assert frequent(lines) == [("Revisión de caldera", None, 4)]


def test_un_concepto_que_no_cabe_en_el_catalogo_no_se_sugiere():
    lines = [line("x" * 201, unit="ud", days_ago=day) for day in range(3)]
    assert frequent(lines) == []


def test_primero_lo_que_mas_se_repite_y_como_mucho_el_limite():
    lines = [
        *(line("Bajante", unit="m", days_ago=day) for day in range(3)),
        *(line("Alicatado", unit="m2", days_ago=day) for day in range(5)),
        *(line("Rejuntado", unit="m2", days_ago=day) for day in range(3)),
    ]
    found = frequent_concepts(lines, today=TODAY, catalog=(), limit=2)
    assert found == (
        FrequentConcept(concept="Alicatado", unit="m2", line_count=5),
        FrequentConcept(concept="Bajante", unit="m", line_count=3),
    )


@given(st.integers(min_value=0, max_value=10_000))
def test_las_sugerencias_no_dependen_del_orden_de_las_lineas(seed):
    lines = [
        *(line("Bajante", "18.00", unit="m", days_ago=day) for day in range(4)),
        *(line("Alicatado", "30.00", unit="m2", days_ago=day) for day in range(4)),
        *(line("Punto de luz", unit="ud", days_ago=day) for day in range(3)),
    ]
    shuffled = list(lines)
    random.Random(seed).shuffle(shuffled)
    assert frequent(shuffled) == frequent(lines)


# ------------------------------------------------------------------ descartadas


@pytest.mark.parametrize(
    ("concept", "unit", "left"),
    [
        # Otra forma de escribir lo mismo también está descartada.
        ("PUNTO  de luz.", "Uds.", []),
        # Sin unidad, vale para cualquiera.
        ("Punto de luz", None, []),
        # Otra unidad es otra sugerencia.
        ("Punto de luz", "m", ["Punto de luz"]),
        ("Punto de luz conmutado", "ud", ["Punto de luz"]),
    ],
)
def test_una_sugerencia_descartada_no_vuelve(concept, unit, left):
    lines = [line("Punto de luz", unit="ud", days_ago=day) for day in range(3)]
    found = frequent_concepts(
        lines,
        today=TODAY,
        catalog=(),
        limit=20,
        dismissed=(DismissedSuggestion.of(concept, unit),),
    )
    assert [entry.concept for entry in found] == left


def test_no_se_descarta_un_concepto_vacio():
    with pytest.raises(InvalidCatalogItemError):
        DismissedSuggestion.of(" .. ", "ud")


# --------------------------------------------- la línea que nombra el agente


@pytest.mark.req("RF-FA-10")
@pytest.mark.parametrize(
    ("concept", "expected"),
    [
        ("punto de luz", 1),  # el mismo concepto, sin mayúsculas
        ("Alicatado.", 0),  # con la puntuación del final
        ("baño alicatado", None),  # no contiene todas sus palabras en ninguna
        ("luz", None),  # dos líneas la contienen: no se adivina
        ("enchufe doble", 3),  # todas sus palabras, en otro orden
        ("", None),
    ],
)
def test_la_linea_que_nombra_el_agente_es_la_unica_que_encaja(concept, expected):
    lines = ["Alicatado", "Punto de luz", "Punto de luz exterior", "Doble enchufe de superficie"]
    assert find_concept(lines, concept) == expected


@pytest.mark.req("RF-FA-10")
def test_con_dos_lineas_que_se_llaman_igual_no_se_elige_ninguna():
    assert find_concept(["Punto de luz", "punto de luz"], "Punto de luz") is None
