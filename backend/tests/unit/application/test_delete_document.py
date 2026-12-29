"""Borrar un documento descartado o fallido, con sus ficheros (S4-11, ADR-039)."""

import asyncio
from dataclasses import replace
from uuid import uuid4

import pytest

from kapataz.application.use_cases.documents.common import DocumentNotFoundError
from kapataz.application.use_cases.documents.delete_document import DeleteDocument
from kapataz.application.use_cases.import_document import photos_file_key, source_file_key
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.errors import InvalidDocumentTransitionError
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import (
    FailureReason,
    OtherDocumentKind,
    SourceDocument,
)
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.fakes.file_storage import MemoryFileStorage
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.unit.domain.document_factories import CUSTOMER_ID, LATER, in_review, read, uploaded

pytestmark = pytest.mark.req("RN-08")


class Setup:
    def __init__(self) -> None:
        self.factory = MemoryUnitOfWorkFactory()
        self.storage = MemoryFileStorage()
        self.tenant_id = TenantId(uuid4())

    def store(self, document: SourceDocument) -> SourceDocument:
        owned = replace(document, tenant_id=self.tenant_id)
        self.factory.state.documents[owned.id] = owned
        self.storage.files[source_file_key(owned)] = b"%PDF"
        self.storage.files[photos_file_key(owned)] = b"fotos"
        return owned

    def delete(self, document: SourceDocument, tenant_id: TenantId | None = None) -> None:
        use_case = DeleteDocument(self.factory, self.storage, FakeSubscriptions())
        asyncio.run(use_case.execute(tenant_id or self.tenant_id, document.id))


@pytest.mark.req("RF-IN-02")
@pytest.mark.parametrize(
    "document",
    [
        pytest.param(lambda: read().fail(FailureReason.ENCRYPTED), id="fallido"),
        pytest.param(
            lambda: read().discard_as_other(OtherDocumentKind.COMMUNITY_LETTER), id="descartado"
        ),
    ],
)
def test_borra_la_fila_y_sus_ficheros_y_no_los_de_otro_documento(document):
    setup = Setup()
    kept = setup.store(replace(uploaded(), id=SourceDocumentId(uuid4())))
    deleted = setup.store(document())

    setup.delete(deleted)

    assert setup.factory.state.documents == {kept.id: kept}
    assert set(setup.storage.files) == {source_file_key(kept), photos_file_key(kept)}
    with pytest.raises(DocumentNotFoundError):
        setup.delete(deleted)


@pytest.mark.parametrize(
    "document",
    [
        pytest.param(uploaded, id="en la cola"),
        pytest.param(read, id="leyendose"),
        pytest.param(in_review, id="en revision"),
        pytest.param(lambda: in_review().exclude(), id="excluido"),
        pytest.param(
            lambda: in_review().approve(historical_id=uuid4(), customer_id=CUSTOMER_ID, at=LATER)[
                0
            ],
            id="aprobado",
        ),
    ],
)
def test_en_otro_estado_no_se_borra(document):
    setup = Setup()
    kept = setup.store(document())
    files = dict(setup.storage.files)

    with pytest.raises(InvalidDocumentTransitionError):
        setup.delete(kept)

    assert setup.factory.state.documents == {kept.id: kept}
    assert setup.storage.files == files


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_el_de_otra_cuenta_no_existe():
    setup = Setup()
    failed = setup.store(read().fail(FailureReason.ENCRYPTED))
    files = dict(setup.storage.files)

    with pytest.raises(DocumentNotFoundError):
        setup.delete(failed, TenantId(uuid4()))

    assert setup.factory.state.documents == {failed.id: failed}
    assert setup.storage.files == files


def test_si_el_disco_no_deja_borrar_el_documento_sigue_para_repetirlo():
    setup = Setup()
    failed = setup.store(read().fail(FailureReason.ENCRYPTED))
    setup.storage.fail_on_delete = True

    with pytest.raises(OSError, match="simulado"):
        setup.delete(failed)
    assert setup.factory.state.documents == {failed.id: failed}

    setup.storage.fail_on_delete = False
    setup.delete(failed)
    assert setup.factory.state.documents == {}
    assert setup.storage.files == {}
