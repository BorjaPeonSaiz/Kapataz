"""El dataset de recuperación casa con el generador sintético (docs/04-evaluacion-ia.md §4.3).

``evals/retrieval/queries.json`` guarda, para cada consulta, una regla sobre
las etiquetas del generador, la revisión a mano y la lista de relevantes. Si
el generador o la verdad de referencia cambian, esta prueba falla: la verdad
de recuperación hay que revisarla otra vez a mano.
"""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from retrieval_dataset import (
    DEV_QUERIES,
    EXTRACTION_MANIFEST,
    TEST_QUERIES,
    TEST_QUERIES_FILE,
    QueryKind,
    Rule,
    Split,
    check,
    check_test_set,
    corpus,
    derive,
    load_dataset,
)

pytestmark = pytest.mark.req("RF-CO-04")


@pytest.fixture(scope="module")
def dataset():
    return load_dataset()


def test_la_verdad_versionada_casa_con_el_generador(dataset):
    assert check(dataset) == []


def test_las_sesenta_de_queries_json_son_de_desarrollo(dataset):
    # Las 40 de prueba van aparte, en queries-test.json (Borja, 02/12/2026).
    assert len(dataset.split(Split.DEV)) == DEV_QUERIES == 60
    assert dataset.split(Split.TEST) == ()
    assert TEST_QUERIES == 40


def test_el_corpus_son_las_facturas_aprobadas_de_la_demo(dataset):
    documents = corpus(dataset.seed)

    # Ni trampas, ni «otros», ni las que entran en revisión: solo lo aprobado (RN-08).
    assert {doc.trade.value for doc in documents.values()} == {"electricista", "albanil"}
    assert all(key.startswith(f"{doc.trade.value}/doc-") for key, doc in documents.items())


def test_hay_consultas_sin_relevantes_y_solo_esas_van_vacias(dataset):
    empty = [q for q in dataset.queries if not q.relevant]

    assert empty
    assert all(q.kind is QueryKind.NO_RELEVANT and q.rule is None for q in empty)


def test_una_lista_que_no_sale_de_la_regla_se_detecta(dataset):
    query = next(q for q in dataset.queries if q.relevant)
    tampered = replace(query, relevant=query.relevant - {min(query.relevant)})

    problems = check(replace(dataset, queries=(tampered, *dataset.queries[1:])))

    assert any(query.id in problem and "ya no casa" in problem for problem in problems)


def test_una_etiqueta_que_ya_no_existe_se_detecta(dataset):
    query = next(q for q in dataset.queries if q.rule is not None and q.rule.jobs)
    tampered = replace(query, rule=Rule(jobs=frozenset({"Trabajo que no existe"})))

    problems = check(replace(dataset, queries=(tampered, *dataset.queries[1:])))

    assert any("no existen" in problem for problem in problems)


def test_si_cambia_la_verdad_de_extraccion_avisa(dataset, tmp_path: Path):
    manifest = json.loads(EXTRACTION_MANIFEST.read_text(encoding="utf-8"))
    manifest["dataset_sha256"] = "0" * 64
    changed = tmp_path / "manifest.json"
    changed.write_text(json.dumps(manifest), encoding="utf-8")

    problems = check(dataset, manifest=changed)

    assert any("evals/extraction ha cambiado" in problem for problem in problems)


def test_la_revision_a_mano_suma_y_resta_a_la_regla(dataset):
    documents = corpus(dataset.seed)
    query = next(q for q in dataset.queries if len(q.relevant) >= 2)
    kept, dropped = sorted(query.relevant)[:2]
    reviewed = replace(query, review=replace(query.review, remove=frozenset({dropped})))

    assert kept in derive(reviewed, documents)
    assert dropped not in derive(reviewed, documents)


# ------------------------------------------------------------------ prueba a ciegas


@pytest.fixture(scope="module")
def test_set():
    return load_dataset(TEST_QUERIES_FILE)


def test_la_prueba_a_ciegas_casa_con_el_generador(test_set, dataset):
    assert check_test_set(test_set, dataset) == []


def test_la_prueba_a_ciegas_son_cuarenta_de_los_dos_oficios_y_los_cinco_tipos(test_set):
    assert len(test_set.queries) == TEST_QUERIES == 40
    assert test_set.split(Split.TEST) == test_set.queries
    assert {(q.trade.value, q.kind) for q in test_set.queries} == {
        (trade, kind) for trade in ("electricista", "albanil") for kind in QueryKind
    }


def test_un_id_de_queries_json_en_la_prueba_se_detecta(test_set, dataset):
    taken = replace(test_set.queries[0], id=dataset.queries[0].id)

    problems = check_test_set(replace(test_set, queries=(taken, *test_set.queries[1:])), dataset)

    assert any("el id ya es de una consulta" in problem for problem in problems)


def test_un_texto_de_queries_json_en_la_prueba_se_detecta(test_set, dataset):
    original = dataset.queries[0]
    query = next(q for q in test_set.queries if q.trade is original.trade)
    # Ni las mayúsculas, ni las tildes, ni los espacios lo esconden.
    copied = replace(query, text=f"  {original.text.upper()} ".replace("Ñ", "N"))
    queries = tuple(copied if q is query else q for q in test_set.queries)

    problems = check_test_set(replace(test_set, queries=queries), dataset)

    assert any(query.id in problem and "repite" in problem for problem in problems)


def test_un_documento_que_no_existe_en_la_prueba_se_detecta(test_set, dataset):
    query = next(q for q in test_set.queries if q.relevant)
    invented = f"{query.trade.value}/doc-999"
    tampered = replace(query, relevant=query.relevant | {invented})
    queries = tuple(tampered if q is query else q for q in test_set.queries)

    problems = check_test_set(replace(test_set, queries=queries), dataset)

    assert any(invented in problem and "no es una factura" in problem for problem in problems)


def test_una_consulta_de_desarrollo_en_la_prueba_se_detecta(test_set, dataset):
    moved = replace(test_set.queries[0], split=Split.DEV)

    problems = check_test_set(replace(test_set, queries=(moved, *test_set.queries[1:])), dataset)

    assert any("solo lleva consultas de prueba" in problem for problem in problems)
