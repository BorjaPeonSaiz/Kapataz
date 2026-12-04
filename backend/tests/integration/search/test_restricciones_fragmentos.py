"""Un fragmento o un vector que no tiene sentido no entra (RF-CO-04, ADR-007, migración 0015).

Los ``CHECK`` y las claves de ``chunks`` y ``chunk_embeddings`` impiden lo que
el indexado no debería escribir nunca: un fragmento de dos documentos o de
ninguno, una clase que no es la de su histórico, una línea sin posición, un
texto vacío, dos fragmentos para lo mismo, otro cliente que el del histórico,
un modelo sin nombre válido o un vector nulo. Se prueba con el rol de la app y
nada se confirma (``attempt``).
"""

import pytest

from kapataz.domain.documents.extraction import DocumentKind
from tests.integration.conftest import APP_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.integration.persistence.sql_support import attempt
from tests.search_support import (
    INSERT_CHUNK,
    INSERT_EMBEDDING,
    MODEL_A,
    add_chunk,
    chunk_params,
    embedding_params,
)

pytestmark = pytest.mark.req("RF-CO-04")

_CHECK = "23514"
_UNIQUE = "23505"
_FOREIGN_KEY = "23503"


@pytest.fixture
def documents(approve):
    """Una factura y un presupuesto aprobados de la misma cuenta."""
    _, invoice = approve(DocumentKind.INVOICE)
    _, quote = approve(DocumentKind.QUOTE, like=invoice)
    return invoice, quote


# Cada caso cambia una fila válida de modo que solo incumpla una restricción.
# ``_QUOTE`` se cambia por el presupuesto de la cuenta.
_QUOTE = object()
_CHUNK_CASES: dict[str, tuple[dict[str, object], str]] = {
    "de_dos_documentos": (
        {"historical_quote_id": _QUOTE},
        "ck_chunks_one_document",
    ),
    "de_ningun_documento": (
        {"historical_invoice_id": None, "document_kind": "presupuesto"},
        "ck_chunks_one_document",
    ),
    "clase_que_no_es_la_de_su_historico": (
        {"document_kind": "presupuesto"},
        "ck_chunks_document_kind",
    ),
    "clase_desconocida": (
        {"document_kind": "albaran"},
        "ck_chunks_document_kind",
    ),
    "tipo_de_fragmento_desconocido": (
        {"chunk_kind": "pagina"},
        "ck_chunks_chunk_kind",
    ),
    "linea_sin_posicion": (
        {"chunk_kind": "line", "line_position": None},
        "ck_chunks_line_position",
    ),
    "documento_con_posicion": (
        {"line_position": 0},
        "ck_chunks_line_position",
    ),
    "posicion_negativa": (
        {"chunk_kind": "line", "line_position": -1},
        "ck_chunks_line_position",
    ),
    "texto_vacio": ({"content": ""}, "ck_chunks_content"),
    "texto_en_blanco": ({"content": " \n\t "}, "ck_chunks_content"),
    "texto_demasiado_largo": (
        {"content": "a" * 8001},
        "ck_chunks_content",
    ),
}


@pytest.mark.parametrize("case", list(_CHUNK_CASES))
def test_la_base_de_datos_rechaza_fragmentos_imposibles(database, documents, case):
    invoice, quote = documents
    change, constraint = _CHUNK_CASES[case]
    resolved = {key: quote.id if value is _QUOTE else value for key, value in change.items()}
    params = {**chunk_params(invoice, "Reforma del baño"), **resolved}

    rejected = attempt(database, APP_ROLE, [(INSERT_CHUNK, params)], tenant_id=invoice.tenant_id)

    assert rejected is not None, case
    assert rejected.sqlstate == _CHECK, rejected
    assert constraint in rejected.message, rejected


def test_un_fragmento_valido_entra_con_su_tsvector(database, documents):
    invoice, quote = documents
    statements = [
        (INSERT_CHUNK, chunk_params(invoice, "Reforma del baño")),
        (INSERT_CHUNK, chunk_params(invoice, "Alicatado", line_position=1)),
        (INSERT_CHUNK, chunk_params(quote, "Pintura", line_position=0)),
        (INSERT_CHUNK, chunk_params(invoice, "x" * 8000, line_position=0)),
    ]

    assert attempt(database, APP_ROLE, statements, tenant_id=invoice.tenant_id) is None


@pytest.mark.parametrize("line_position", [None, 0], ids=["documento", "linea"])
def test_un_documento_o_una_linea_tienen_un_solo_fragmento(database, documents, line_position):
    invoice, _ = documents
    add_chunk(database, invoice, "Reforma del baño", line_position=line_position)

    rejected = attempt(
        database,
        APP_ROLE,
        [(INSERT_CHUNK, chunk_params(invoice, "Otra vez", line_position=line_position))],
        tenant_id=invoice.tenant_id,
    )

    assert rejected is not None
    assert rejected.sqlstate == _UNIQUE
    assert "uq_chunks_position" in rejected.message


def test_el_cliente_del_fragmento_es_el_de_su_historico(database, documents):
    invoice, _ = documents
    # Otro cliente de la misma cuenta: la clave incluye el cliente del histórico.
    [(other_customer,)] = run_sql(
        database,
        APP_ROLE,
        "INSERT INTO customers (id, tenant_id, name, created_at) "
        "VALUES (gen_random_uuid(), :t, 'Otro cliente', now()) RETURNING id",
        {"t": invoice.tenant_id},
        tenant_id=invoice.tenant_id,
    )
    params = {**chunk_params(invoice, "Reforma del baño"), "customer_id": other_customer}

    rejected = attempt(database, APP_ROLE, [(INSERT_CHUNK, params)], tenant_id=invoice.tenant_id)

    assert rejected is not None
    assert rejected.sqlstate == _FOREIGN_KEY
    assert "fk_chunks_historical_invoice" in rejected.message


@pytest.mark.parametrize(
    ("model", "vector", "constraint"),
    [
        pytest.param("", [1.0, 0.0], "ck_chunk_embeddings_model", id="modelo_vacio"),
        pytest.param("mi modelo", [1.0, 0.0], "ck_chunk_embeddings_model", id="modelo_con_espacio"),
        pytest.param("m" * 201, [1.0, 0.0], None, id="modelo_demasiado_largo"),
        pytest.param(MODEL_A, [0.0, 0.0, 0.0], "ck_chunk_embeddings_not_zero", id="vector_nulo"),
    ],
)
def test_la_base_de_datos_rechaza_vectores_imposibles(
    database, documents, model, vector, constraint
):
    invoice, _ = documents
    chunk_id = add_chunk(database, invoice, "Reforma del baño")

    rejected = attempt(
        database,
        APP_ROLE,
        [(INSERT_EMBEDDING, embedding_params(invoice.tenant_id, chunk_id, model, vector))],
        tenant_id=invoice.tenant_id,
    )

    assert rejected is not None
    if constraint is None:
        # varchar(200) corta antes que el CHECK.
        assert rejected.sqlstate == "22001", rejected
    else:
        assert rejected.sqlstate == _CHECK, rejected
        assert constraint in rejected.message, rejected


def test_la_app_no_modifica_fragmentos_ni_vectores_en_sitio(database):
    rows = run_sql(
        database,
        APP_ROLE,
        "SELECT t, has_table_privilege(current_user, t, 'SELECT'), "
        "has_table_privilege(current_user, t, 'INSERT'), "
        "has_table_privilege(current_user, t, 'UPDATE'), "
        "has_table_privilege(current_user, t, 'DELETE'), "
        "has_table_privilege(current_user, t, 'TRUNCATE') "
        "FROM unnest(ARRAY['chunks', 'chunk_embeddings']) t ORDER BY t",
    )
    # Reindexar es borrar e insertar; el cliente lo cambia la cascada, no la app.
    assert rows == [
        ("chunk_embeddings", True, True, False, True, False),
        ("chunks", True, True, False, True, False),
    ]
