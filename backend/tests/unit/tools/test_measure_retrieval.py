"""Las métricas de recuperación de ``measure_retrieval`` (docs/04-evaluacion-ia.md §4.3).

recall@5 capado, |rel ∩ top5| / min(|rel|, 5); recall@5 sin capar, |rel ∩ top5| / |rel|;
MRR@5, 1 / posición del primer relevante en los 5 primeros. Las consultas sin
relevantes no cuentan en ninguna (Borja, 01/12/2026). Datos escritos para la
prueba, no sacados del dataset.
"""

import asyncio
from types import SimpleNamespace

import pytest

from measure_retrieval import (
    Database,
    MeasureError,
    QueryScore,
    aggregate,
    check_connected_database,
    percentile,
    score_query,
)

pytestmark = pytest.mark.req("RF-CO-04")

RANKED = ("d1", "d2", "d3", "d4", "d5")


def test_recall_capado_llega_a_1_con_mas_de_cinco_relevantes_y_los_cinco_acertados():
    relevant = {f"d{i}" for i in range(1, 9)}

    score = score_query(relevant, RANKED)

    assert score == QueryScore(recall=1.0, recall_uncapped=5 / 8, reciprocal_rank=1.0)


def test_con_menos_de_cinco_relevantes_capado_y_sin_capar_coinciden():
    score = score_query({"d2", "d9"}, RANKED)

    assert score is not None
    assert score.recall == score.recall_uncapped == 0.5
    assert score.reciprocal_rank == 0.5


def test_solo_cuentan_los_cinco_primeros():
    ranked = (*RANKED, "d6", "d7")

    score = score_query({"d6", "d7"}, ranked)

    assert score == QueryScore(recall=0.0, recall_uncapped=0.0, reciprocal_rank=0.0)


def test_el_rango_reciproco_es_el_del_primer_relevante():
    assert score_query({"d4", "d5"}, RANKED) == QueryScore(
        recall=1.0, recall_uncapped=1.0, reciprocal_rank=0.25
    )


def test_menos_de_cinco_resultados_no_cambia_el_denominador():
    # Solo texto puede devolver menos de 5: lo que falta cuenta como fallo.
    score = score_query({"d1", "d2", "d3"}, ("d1",))

    assert score == QueryScore(recall=1 / 3, recall_uncapped=1 / 3, reciprocal_rank=1.0)


def test_una_consulta_sin_relevantes_no_se_puntua():
    assert score_query(set(), RANKED) is None
    assert score_query((), ()) is None


def test_la_media_salta_las_consultas_sin_relevantes():
    scores = [
        QueryScore(recall=1.0, recall_uncapped=0.5, reciprocal_rank=1.0),
        None,
        QueryScore(recall=0.0, recall_uncapped=0.0, reciprocal_rank=0.0),
    ]

    metrics = aggregate(scores)

    assert metrics.queries == 2
    assert metrics.recall == 0.5
    assert metrics.recall_uncapped == 0.25
    assert metrics.mrr == 0.5


def test_sin_ninguna_consulta_con_relevantes_no_hay_media():
    with pytest.raises(ValueError, match="relevantes"):
        aggregate([None, None])


def test_un_documento_repetido_en_los_resultados_invalida_la_medida():
    with pytest.raises(MeasureError):
        score_query({"d1"}, ("d1", "d1", "d2"))


def test_percentil_por_rango_mas_cercano():
    values = [float(v) for v in range(1, 21)]

    assert percentile(values, 0.5) == 10.0
    assert percentile(values, 0.95) == 19.0
    assert percentile([7.0], 0.95) == 7.0


@pytest.mark.parametrize(
    ("app", "migration"),
    [
        ("postgresql://a:b@h/kapataz", "postgresql://o:p@h/kapataz"),
        ("postgresql://a:b@h/kapataz_medir", "postgresql://o:p@h/kapataz"),
        ("postgresql://a:b@h/kapataz_medir", "postgresql://o:p@h/otra_medir"),
    ],
)
def test_solo_vacia_una_base_de_datos_desechable(app, migration):
    with pytest.raises(MeasureError):
        Database(app_url=app, migration_url=migration).check_disposable()


def test_acepta_una_base_de_datos_de_medida():
    Database(
        app_url="postgresql://a:b@h/kapataz_medir", migration_url="postgresql://o:p@h/kapataz_medir"
    ).check_disposable()


@pytest.mark.parametrize(
    "query",
    ["?database=kapataz", "?dbname=kapataz", "?service=produccion", "?DataBase=kapataz"],
)
@pytest.mark.parametrize("which", ["app", "migration"])
def test_no_admite_elegir_la_base_de_datos_con_parametros(query, which):
    # S5-06: el dialecto asyncpg pasa los parámetros de la URL a la conexión,
    # y «?database=» saltaba la guarda del nombre.
    urls = {
        "app": "postgresql://a:b@h/kapataz_medir",
        "migration": "postgresql://o:p@h/kapataz_medir",
    }
    urls[which] += query
    with pytest.raises(MeasureError, match="parámetros"):
        Database(app_url=urls["app"], migration_url=urls["migration"]).check_disposable()


class _Connection:
    """Lo mínimo de ``AsyncConnection`` para ``SELECT current_database()``."""

    def __init__(self, name: str) -> None:
        self._name = name
        self.statements: list[str] = []

    async def execute(self, statement):
        self.statements.append(str(statement))
        return SimpleNamespace(scalar_one=lambda: self._name)


@pytest.mark.parametrize(
    ("connected", "expected"),
    [("kapataz", "kapataz_medir"), ("otra_medir", "kapataz_medir"), ("kapataz", "kapataz")],
)
def test_antes_de_vaciar_comprueba_a_que_base_de_datos_se_ha_conectado(connected, expected):
    connection = _Connection(connected)

    with pytest.raises(MeasureError):
        asyncio.run(check_connected_database(connection, expected))  # type: ignore[arg-type]
    assert connection.statements == ["SELECT current_database()"]


def test_acepta_la_base_de_datos_de_medida_a_la_que_se_ha_conectado():
    asyncio.run(check_connected_database(_Connection("kapataz_medir"), "kapataz_medir"))  # type: ignore[arg-type]
