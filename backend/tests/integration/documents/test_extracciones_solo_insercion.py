"""Una extracción y sus campos no se modifican: cada corrección es otra fila (RF-IN-06, ADR-017).

La extracción del modelo se conserva para medir RNF-06 y RF-IN-04. Ni el
propietario la cambia por SQL directo (``KZF08``), un campo no se borra suelto
y a una extracción ya guardada no se le añade ninguno.
"""

import asyncio
from dataclasses import replace

import pytest

from kapataz.domain.documents.extraction import ExtractionOrigin
from tests.billing_support import create_account
from tests.documents_support import add_in_review, fresh_extraction
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.integration.persistence.sql_support import attempt
from tests.unit.domain.document_factories import PROFESSIONAL, ok

pytestmark = pytest.mark.req("RF-IN-06")

_UPDATES = {
    "extractions": "UPDATE extractions SET kind = kind WHERE id = :e",
    "extraction_fields": (
        "UPDATE extraction_fields SET value = value WHERE extraction_id = :e AND path = 'number'"
    ),
}


@pytest.fixture
def in_review(app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    document = asyncio.run(add_in_review(app_factory, tenant_id))
    assert document.extraction is not None
    return tenant_id, document


@pytest.mark.parametrize("table", list(_UPDATES))
def test_ni_la_extraccion_ni_sus_campos_se_actualizan(database, in_review, table):
    tenant_id, document = in_review
    params = {"e": document.extraction.id}

    owner = attempt(database, OWNER_ROLE, [(_UPDATES[table], params)])
    app = attempt(database, APP_ROLE, [(_UPDATES[table], params)], tenant_id=tenant_id)

    # El propietario choca con el trigger; la app, antes, con su falta de permiso.
    assert owner is not None
    assert owner.sqlstate == "KZF08", owner
    assert app is not None
    assert app.sqlstate == "42501", app


def test_un_campo_no_se_borra_suelto_ni_se_anade_despues(database, in_review):
    tenant_id, document = in_review
    extraction_id = document.extraction.id

    deleted = attempt(
        database,
        OWNER_ROLE,
        [
            (
                "DELETE FROM extraction_fields WHERE extraction_id = :e AND path = 'number'",
                {"e": extraction_id},
            )
        ],
    )
    added = attempt(
        database,
        APP_ROLE,
        [
            (
                (
                    "INSERT INTO extraction_fields (tenant_id, extraction_id, path, value, "
                    "confidence) VALUES (:t, :e, 'comentario', 'añadido', 'high')"
                ),
                {"t": tenant_id, "e": extraction_id},
            )
        ],
        tenant_id=tenant_id,
    )

    assert deleted is not None
    assert deleted.sqlstate == "KZF08", deleted
    assert added is not None
    assert added.sqlstate == "KZF08", added
    assert "no cuadra" in added.message


def test_una_extraccion_sin_sus_campos_no_se_confirma(database, in_review):
    tenant_id, document = in_review
    rejection = attempt(
        database,
        APP_ROLE,
        [
            (
                (
                    "INSERT INTO extractions (id, tenant_id, source_document_id, origin, kind, "
                    "field_count, created_at) "
                    "VALUES (gen_random_uuid(), :t, :d, 'review', 'factura', 3, now())"
                ),
                {"t": tenant_id, "d": document.id},
            )
        ],
        tenant_id=tenant_id,
    )
    assert rejection is not None
    assert rejection.sqlstate == "KZF08", rejection


def test_la_correccion_es_otra_fila_y_la_del_modelo_se_conserva(database, app_factory, in_review):
    tenant_id, document = in_review
    model = document.extraction
    correction = replace(fresh_extraction(), origin=ExtractionOrigin.REVIEW, number=ok("2025-0043"))

    async def correct() -> None:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            current = await uow.documents.get_for_update(document.id)
            assert current is not None
            await uow.documents.save(current.correct(correction, professional_tax_id=PROFESSIONAL))
            await uow.commit()

    asyncio.run(correct())

    async def load():
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await uow.documents.get(document.id)

    stored = asyncio.run(load())
    assert stored is not None
    assert stored.extraction == correction
    assert model is not None
    # La del modelo sigue en su fila, con todos sus campos (RNF-06 se mide con ella).
    rows = run_sql(
        database,
        OWNER_ROLE,
        "SELECT e.id, e.origin, e.field_count, count(f.extraction_id) "
        "FROM extractions e LEFT JOIN extraction_fields f ON f.extraction_id = e.id "
        "WHERE e.source_document_id = :d GROUP BY e.id ORDER BY e.origin",
        {"d": document.id},
    )
    [(model_id, model_origin, declared, stored_fields), (review_id, review_origin, *_)] = rows
    assert (model_id, model_origin) == (model.id, "model")
    assert declared == stored_fields > 0
    assert (review_id, review_origin) == (correction.id, "review")


def test_solo_hay_una_extraccion_del_modelo_por_documento(database, in_review):
    tenant_id, document = in_review
    rejection = attempt(
        database,
        APP_ROLE,
        [
            (
                (
                    "INSERT INTO extractions (id, tenant_id, source_document_id, origin, kind, "
                    "field_count, created_at) "
                    "VALUES (gen_random_uuid(), :t, :d, 'model', 'factura', 1, now())"
                ),
                {"t": tenant_id, "d": document.id},
            )
        ],
        tenant_id=tenant_id,
    )
    assert rejection is not None
    assert rejection.sqlstate == "23505", rejection
    assert "uq_extractions_model" in rejection.message
