"""El mismo PDF no entra dos veces en una cuenta; en otra cuenta, sí (RF-IN-07, ADR-017).

La huella (SHA-256 de los bytes) es única por cuenta en la base de datos
(``uq_source_documents_tenant_id_content_hash``): también si dos subidas
iguales llegan a la vez, solo entra una, y la otra no deja su fichero.
"""

import asyncio
from uuid import uuid4

import pytest

from kapataz.application.use_cases.import_document import ImportDocument
from kapataz.domain.documents.content_hash import ContentHash
from kapataz.domain.documents.errors import DuplicateDocumentError
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.storage.local_file_storage import LocalFileStorage
from tests.billing_support import SEED_AT, create_account
from tests.documents_support import add_document, new_document
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.integration.persistence.sql_support import attempt, run_transaction

pytestmark = pytest.mark.req("RF-IN-07")

PDF = b"%PDF-1.7 factura repetida"
_INSERT = (
    "INSERT INTO source_documents "
    "(id, tenant_id, filename, content_hash, status, origin, uploaded_at) "
    "VALUES (:id, :t, 'Factura.pdf', :hash, 'uploaded', 'pdf', now())"
)


def _insert(tenant_id, content_hash: str) -> tuple[str, dict[str, object]]:
    return _INSERT, {"id": uuid4(), "t": tenant_id, "hash": content_hash}


def test_el_mismo_hash_en_la_misma_cuenta_falla_y_en_otra_pasa(database, app_factory):
    mine = asyncio.run(create_account(app_factory))
    other = asyncio.run(create_account(app_factory))
    content_hash = ContentHash.of(f"%PDF {uuid4()}".encode()).value
    run_transaction(database, APP_ROLE, [_insert(mine, content_hash)], tenant_id=mine)

    # Ni siquiera el propietario, que no pasa por RLS, mete un duplicado.
    for role in (OWNER_ROLE, APP_ROLE):
        rejection = attempt(database, role, [_insert(mine, content_hash)], tenant_id=mine)
        assert rejection is not None, role
        assert rejection.sqlstate == "23505", rejection
        assert "uq_source_documents_tenant_id_content_hash" in rejection.message

    assert attempt(database, APP_ROLE, [_insert(other, content_hash)], tenant_id=other) is None


def test_el_repositorio_devuelve_el_documento_que_ya_estaba(app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    first = asyncio.run(add_document(app_factory, new_document(tenant_id, content=PDF)))

    with pytest.raises(DuplicateDocumentError) as duplicate:
        asyncio.run(add_document(app_factory, new_document(tenant_id, content=PDF)))

    assert duplicate.value.existing_id == first.id


def test_dos_subidas_iguales_a_la_vez_dejan_un_documento_una_tarea_y_un_fichero(
    database, app_factory, tmp_path
):
    tenant_id = asyncio.run(create_account(app_factory))
    storage = LocalFileStorage(tmp_path)
    importer = ImportDocument(app_factory, storage, FrozenClock(SEED_AT))
    content = f"%PDF-1.7 {uuid4()}".encode()

    async def both() -> tuple[object, object]:
        return await asyncio.gather(
            importer.execute(tenant_id, "Factura.pdf", content),
            importer.execute(tenant_id, "Factura (1).pdf", content),
            return_exceptions=True,
        )

    results = asyncio.run(both())

    imported = [result for result in results if not isinstance(result, BaseException)]
    duplicates = [result for result in results if isinstance(result, DuplicateDocumentError)]
    assert len(imported) == 1, results
    assert len(duplicates) == 1, results
    documents = run_sql(
        database,
        OWNER_ROLE,
        "SELECT id FROM source_documents WHERE tenant_id = :t",
        {"t": tenant_id},
    )
    assert [row[0] for row in documents] == [imported[0].id]  # type: ignore[attr-defined]
    jobs = run_sql(
        database,
        OWNER_ROLE,
        "SELECT count(*) FROM procrastinate.procrastinate_jobs WHERE lock = :lock",
        {"lock": f"cuenta:{tenant_id}"},
    )
    assert jobs == [(1,)]
    # El fichero de la subida rechazada no se queda en el disco.
    files = [path for path in tmp_path.rglob("*") if path.is_file()]
    assert [path.name for path in files] == [str(imported[0].id)]  # type: ignore[attr-defined]
