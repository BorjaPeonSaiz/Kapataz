"""ImportDocument: alta, fichero y tarea en una transacción (RF-IN-01).

Duplicados por hash de contenido (RF-IN-07).
"""

import asyncio
from uuid import uuid4

import pytest

from kapataz.application.ports.file_storage import FileKey, FileNamespace
from kapataz.application.use_cases.import_document import ImportDocument
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.content_hash import ContentHash
from kapataz.domain.documents.errors import DuplicateDocumentError, InvalidSourceDocumentError
from kapataz.domain.documents.source_document import DocumentStatus
from kapataz.infrastructure.clock import FrozenClock
from tests.billing_support import SEED_AT
from tests.fakes.file_storage import MemoryFileStorage
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory

pytestmark = pytest.mark.req("RF-IN-01")

PDF = b"%PDF-1.7 factura antigua"


def _import(factory, storage, tenant_id, content=PDF, filename="Factura 2025-0042.pdf"):
    use_case = ImportDocument(factory, storage, FrozenClock(SEED_AT))
    return asyncio.run(use_case.execute(tenant_id, filename, content))


def test_da_de_alta_el_documento_guarda_el_fichero_y_encola_su_ingesta():
    factory, storage = MemoryUnitOfWorkFactory(), MemoryFileStorage()
    tenant_id = TenantId(uuid4())

    document = _import(factory, storage, tenant_id)

    assert document.status is DocumentStatus.UPLOADED
    assert document.content_hash == ContentHash.of(PDF)
    assert document.uploaded_at == SEED_AT
    assert factory.state.documents == {document.id: document}
    assert list(factory.state.queued.values()) == [(tenant_id, document.id)]
    # La clave del fichero es la cuenta y el id del documento, no su nombre.
    assert storage.files == {FileKey(tenant_id, FileNamespace.SOURCE_DOCUMENTS, document.id): PDF}


@pytest.mark.req("RF-IN-07")
def test_el_mismo_pdf_en_la_misma_cuenta_es_un_duplicado_y_no_escribe_nada():
    factory, storage = MemoryUnitOfWorkFactory(), MemoryFileStorage()
    tenant_id = TenantId(uuid4())
    first = _import(factory, storage, tenant_id)

    with pytest.raises(DuplicateDocumentError) as raised:
        _import(factory, storage, tenant_id, filename="otro nombre.pdf")

    assert raised.value.existing_id == first.id
    assert raised.value.uploaded_at == first.uploaded_at
    assert str(raised.value) == f"Este PDF ya está importado el {SEED_AT:%d/%m/%Y}."
    assert len(factory.state.documents) == 1
    assert len(factory.state.queued) == 1
    assert len(storage.files) == 1


@pytest.mark.req("RF-IN-07")
@pytest.mark.req("RN-10")
def test_el_mismo_pdf_en_otra_cuenta_no_se_cruza():
    factory, storage = MemoryUnitOfWorkFactory(), MemoryFileStorage()
    mine = _import(factory, storage, TenantId(uuid4()))
    other = _import(factory, storage, TenantId(uuid4()))

    assert mine.content_hash == other.content_hash
    assert mine.id != other.id
    assert len(storage.files) == 2


def test_si_el_alta_falla_no_queda_ni_el_fichero_ni_la_tarea(monkeypatch):
    factory, storage = MemoryUnitOfWorkFactory(), MemoryFileStorage()

    async def broken_enqueue(self, tenant_id, document_id):
        msg = "la cola no responde"
        raise RuntimeError(msg)

    monkeypatch.setattr("tests.fakes.memory_uow.MemoryIngestionQueue.enqueue", broken_enqueue)
    with pytest.raises(RuntimeError, match="la cola no responde"):
        _import(factory, storage, TenantId(uuid4()))

    assert factory.state.documents == {}
    assert factory.state.queued == {}
    assert storage.files == {}


def test_si_el_fichero_no_se_guarda_no_hay_documento():
    factory, storage = MemoryUnitOfWorkFactory(), MemoryFileStorage()
    storage.fail_on_save = True

    with pytest.raises(OSError, match="Disco lleno"):
        _import(factory, storage, TenantId(uuid4()))

    assert factory.state.documents == {}
    assert factory.state.queued == {}


@pytest.mark.owasp("A01")
@pytest.mark.parametrize("filename", ["../../etc/passwd", "a/b.pdf", "c:\\x.pdf", "x\x00.pdf", ""])
def test_un_nombre_con_rutas_o_controles_se_rechaza_antes_de_escribir(filename):
    factory, storage = MemoryUnitOfWorkFactory(), MemoryFileStorage()

    with pytest.raises(InvalidSourceDocumentError):
        _import(factory, storage, TenantId(uuid4()), filename=filename)

    assert storage.files == {}
    assert factory.state.documents == {}
