"""El dataset del agente casa con su esquema, el catálogo y la demo (docs/04-evaluacion-ia.md §4.4).

``evals/agent/cases.json`` guarda, en cada caso con cifras, cómo se calculan
(``derivation``). Si el generador, la verdad de referencia, el catálogo de
herramientas o el propio dataset cambian sin revisarlo, esta prueba falla.
La comprobación contra los casos de uso reales, con PostgreSQL, está en
``tests/integration/queries/test_agent_dataset_cifras.py``.
"""

import copy
from collections import Counter
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from agent_dataset import (
    CATEGORY_SIZES,
    TOTAL_CASES,
    Category,
    Dataset,
    add_up,
    check,
    cost_prices,
    demo,
    derive,
    invoiced,
    load_dataset,
    manifest_problems,
    outstanding,
    price_samples,
    purchased,
    usual,
)
from synthetic.model import Trade

pytestmark = [pytest.mark.req("RNF-07"), pytest.mark.req("RF-CO-04")]


@pytest.fixture(scope="module")
def dataset() -> Dataset:
    return load_dataset()


def _with(dataset: Dataset, index: int, **changes: object) -> Dataset:
    cases = [copy.deepcopy(dict(case)) for case in dataset.cases]
    cases[index].update(changes)
    data = {**dataset.data, "cases": cases}
    return replace(dataset, data=data, cases=tuple(cases))


def _index(dataset: Dataset, case_id: str) -> int:
    return next(i for i, case in enumerate(dataset.cases) if case["id"] == case_id)


def test_el_dataset_versionado_casa_y_su_huella_es_la_del_manifiesto(dataset):
    assert check(dataset) == []
    assert manifest_problems() == []


def test_son_84_preguntas_y_12_de_compras_y_mitad_de_cada_profesional(dataset):
    categories = Counter(case["category"] for case in dataset.cases)
    professionals = Counter(case["professional"] for case in dataset.cases)

    assert TOTAL_CASES == len(dataset.cases) == 96
    assert categories[Category.PURCHASES.value] == 12
    assert categories == {category.value: size for category, size in CATEGORY_SIZES.items()}
    assert min(CATEGORY_SIZES.values()) >= 10
    assert professionals == {"electricista": 48, "albanil": 48}


def test_ninguna_pregunta_espera_una_herramienta_de_escritura(dataset):
    tools = {
        tool for case in dataset.cases for tool in (*case["expected_tools"], *case["allowed_tools"])
    }

    assert not any(tool.startswith("proponer_") for tool in tools)


def test_una_cifra_que_no_sale_de_su_derivacion_se_detecta(dataset):
    index = _index(dataset, "a001")
    changed = _with(dataset, index, expected_figures=["31770.55"])

    assert any("a001: expected_figures no sale de la derivación" in p for p in check(changed))


def test_una_fuente_que_no_es_de_la_demo_se_detecta(dataset):
    index = _index(dataset, "a019")
    changed = _with(dataset, index, expected_sources=["electricista/doc-004"])

    problems = check(changed)

    # doc-004 es una trampa: no está en la demo salvo que el caso la cargue.
    assert any("a019: electricista/doc-004 no es un documento" in p for p in problems)


def test_una_herramienta_de_escritura_o_inexistente_se_detecta(dataset):
    index = _index(dataset, "a065")
    changed = _with(dataset, index, allowed_tools=["proponer_cobro", "borrar_todo"])

    problems = check(changed)

    assert any("«proponer_cobro» es de escritura" in p for p in problems)
    assert any("«borrar_todo» no es una herramienta del catálogo" in p for p in problems)


def test_una_ambigua_que_consulta_importes_se_detecta(dataset):
    index = _index(dataset, "a045")
    changed = _with(dataset, index, allowed_tools=["total_facturado"])

    assert any("una ambigua no consulta importes" in p for p in check(changed))


def test_un_homonimo_por_su_nombre_solo_no_identifica_al_cliente(dataset):
    index = _index(dataset, "a019")
    case = dataset.cases[index]
    params = copy.deepcopy(case["expected_params"])
    params["total_facturado"]["cliente_id"] = "Emelina Belda Bejarano"
    changed = _with(dataset, index, expected_params=params)

    assert any("tiene que ser el nombre de un solo cliente" in p for p in check(changed))


def test_un_parametro_que_no_es_de_la_herramienta_se_detecta(dataset):
    index = _index(dataset, "a001")
    params = copy.deepcopy(dataset.cases[index]["expected_params"])
    params["total_facturado"]["cliente"] = None
    changed = _with(dataset, index, expected_params=params)

    assert any("«total_facturado» no tiene el parámetro «cliente»" in p for p in check(changed))


def test_un_requisito_que_no_esta_en_la_especificacion_se_detecta(dataset):
    index = _index(dataset, "a001")
    changed = _with(dataset, index, requirements=["RF-CO-99"])

    assert any("requisitos que no están en la especificación" in p for p in check(changed))


def test_si_cambia_evals_extraction_hay_que_revisar_los_casos(dataset):
    data = {**dataset.data, "extraction_dataset_sha256": "0" * 64}
    changed = replace(dataset, data=data)

    assert any("evals/extraction ha cambiado" in p for p in check(changed))


def test_el_esquema_rechaza_un_caso_sin_respuesta_de_referencia(dataset):
    index = _index(dataset, "a001")
    cases = [copy.deepcopy(dict(case)) for case in dataset.cases]
    del cases[index]["reference_answer"]
    changed = replace(dataset, data={**dataset.data, "cases": cases}, cases=tuple(cases))

    assert any(p.startswith("esquema: cases/0") for p in check(changed))


def test_lo_facturado_en_la_demo_suma_las_facturas_aprobadas_y_no_las_trampas():
    accounts = demo(20251120)
    electrician = accounts[Trade.ELECTRICIAN]
    everything = invoiced(electrician.invoices, date.min, date.max)

    assert len(everything) == len(electrician.invoices) == 45
    assert len(accounts[Trade.BRICKLAYER].invoices) == 39
    assert set(electrician.traps) == {"electricista/doc-004", "electricista/doc-050"}
    assert add_up(everything).total == sum(inv.base + inv.tax for inv in electrician.invoices)


def test_una_trampa_solo_cuenta_en_el_caso_que_la_carga(dataset):
    accounts = demo(20251120)
    case = dataset.cases[_index(dataset, "a070")]
    without = {**case, "setup": {"approved_documents": []}}

    assert "electricista/doc-050" in derive(case, accounts).sources
    assert "electricista/doc-050" not in derive(without, accounts).sources


def test_el_precio_habitual_es_la_mediana_sin_atipicos_del_dominio():
    electrician = demo(20251120)[Trade.ELECTRICIAN]

    samples = price_samples(electrician.invoices, ["magnetotermico"])
    price = usual(samples)

    # Las líneas de cuadro detalladas mencionan los magnetotérmicos y cuentan
    # como muestra; la MAD las descarta (RN-07).
    assert price is not None
    assert price.excluded_count > 0
    assert price.sample_count + price.excluded_count == len(samples)


def test_cada_categoria_tiene_casos_de_los_dos_profesionales(dataset):
    for category in Category:
        professionals = {c["professional"] for c in dataset.cases if c["category"] == category}
        assert professionals == {"electricista", "albanil"}, category


@pytest.mark.req("RF-FA-06")
@pytest.mark.req("RF-FA-14")
def test_lo_pendiente_de_cobro_sale_de_las_emitidas_y_sus_cobros():
    """La vencida, la cobrada en parte y la sin vencer; la cobrada no; el histórico tampoco."""
    bricklayer = demo(20251120)[Trade.BRICKLAYER]
    everything = bricklayer.with_documents([])

    items = outstanding(everything, date(2026, 7, 6))

    assert [item.invoice.number for item in items] == [
        "FK-2026-0001",
        "FK-2026-0003",
        "FK-2026-0004",
    ]
    assert [item.overdue for item in items] == [True, False, False]
    # La cobrada en parte: lo cobrable (con el 1 % de IRPF ya restado) menos el cobro.
    assert items[1].pending == items[1].collectible - items[1].paid > 0
    assert outstanding(everything, date(2026, 7, 2)) == [
        replace(item, overdue=False) for item in items
    ]
    overdue = outstanding(everything, date(2026, 7, 6), only_overdue=True)
    assert [item.invoice.number for item in overdue] == ["FK-2026-0001"]
    assert outstanding(bricklayer.invoices, date(2026, 7, 6)) == []


@pytest.mark.req("RN-14")
@pytest.mark.req("RN-15")
@pytest.mark.req("RN-16")
def test_lo_comprado_en_la_demo_va_aparte_de_lo_facturado():
    electrician = demo(20251120)[Trade.ELECTRICIAN]

    # Una factura y un albarán sin valorar, que ni suma ni da precio.
    assert [p.counts for p in electrician.purchases] == [False, True]
    [invoice] = purchased(electrician.purchases, date.min, date.max)
    assert add_up([invoice]).total == invoice.base + invoice.tax
    assert purchased(electrician.purchases, date.min, date.max, "Otro") == []
    assert [price for _, price in cost_prices(electrician.purchases, ["detector"])] == [
        Decimal("27.30")
    ]
    sales = {inv.id for inv in (*electrician.invoices, *electrician.issued)}
    assert not sales & {p.id for p in electrician.purchases}


@pytest.mark.req("RN-14")
def test_las_parejas_solo_cambian_el_sentido_y_no_comparten_herramienta(dataset):
    """«¿Cuánto me ha facturado…?» y «¿cuánto le facturé a…?», con el mismo nombre."""
    cases = {case["id"]: case for case in dataset.cases}
    for bought, sold in (("a086", "a019"), ("a091", "a092"), ("a096", "a072")):
        assert "buscar_proveedores" in cases[bought]["expected_tools"]
        assert "total_facturado" not in {
            *cases[bought]["expected_tools"],
            *cases[bought]["allowed_tools"],
        }
        assert "total_facturado" in cases[sold]["expected_tools"] or sold == "a092"
        assert "total_comprado" not in {
            *cases[sold]["expected_tools"],
            *cases[sold]["allowed_tools"],
        }


def test_un_proveedor_que_no_es_de_la_demo_se_detecta(dataset):
    index = _index(dataset, "a085")
    params = copy.deepcopy(dataset.cases[index]["expected_params"])
    params["total_comprado"]["proveedor_id"] = "Contenedores Font S.L."
    changed = _with(dataset, index, expected_params=params)

    assert any("no es un proveedor de la demo" in p for p in check(changed))


def test_un_caso_anterior_a_la_facturacion_de_ejemplo_se_detecta(dataset):
    index = _index(dataset, "a002")
    changed = _with(dataset, index, frozen_date="2026-07-01")

    assert any("a002: frozen_date 2026-07-01 no es posterior" in p for p in check(changed))


def test_las_emitidas_no_cuentan_como_trabajos_parecidos(dataset):
    """Solo se indexa el histórico importado: una emitida nunca es un parecido admisible."""
    accounts = demo(20251120)
    for case in dataset.cases:
        assert not [s for s in derive(case, accounts).acceptable_sources if "/factura/" in s]
