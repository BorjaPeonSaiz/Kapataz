"""ExcludeDocument, ReopenDocument y ListDocuments con la unidad de trabajo en memoria.

Excluir un fallido o un descartado (Borja, 25/11/2026): no toca el histórico
(RN-08) ni la cola, y reabrirlo lo devuelve a donde estaba. El listado cuenta
los motivos de revisión de cada documento con las mismas reglas que el detalle.
"""

import asyncio
from dataclasses import replace
from uuid import uuid4

import pytest

from kapataz.application.ports.documents import DocumentSummary
from kapataz.application.use_cases.documents.common import DocumentNotFoundError
from kapataz.application.use_cases.documents.exclude_document import ExcludeDocument
from kapataz.application.use_cases.documents.list_documents import ListDocuments
from kapataz.application.use_cases.documents.reopen_document import ReopenDocument
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.errors import InvalidDocumentTransitionError
from kapataz.domain.documents.review import SuspiciousContent, SuspiciousContentSource
from kapataz.domain.documents.source_document import (
    DocumentStatus,
    FailureReason,
    OtherDocumentKind,
    SourceDocument,
)
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.unit.domain.document_factories import (
    CUSTOMER_ID,
    LATER,
    PROFESSIONAL,
    extraction,
    in_review,
    read,
    uploaded,
)


def _owned(document: SourceDocument, tenant_id: TenantId) -> SourceDocument:
    return replace(document, tenant_id=tenant_id)


class Setup:
    def __init__(self) -> None:
        self.factory = MemoryUnitOfWorkFactory()
        self.tenant_id = TenantId(uuid4())

    def store(self, document: SourceDocument) -> SourceDocument:
        owned = _owned(document, self.tenant_id)
        self.factory.state.documents[owned.id] = owned
        return owned

    def exclude(self, document: SourceDocument, tenant_id: TenantId | None = None):
        use_case = ExcludeDocument(self.factory, FakeSubscriptions())
        return asyncio.run(use_case.execute(tenant_id or self.tenant_id, document.id))

    def reopen(self, document: SourceDocument, tenant_id: TenantId | None = None):
        use_case = ReopenDocument(self.factory, FakeSubscriptions())
        return asyncio.run(use_case.execute(tenant_id or self.tenant_id, document.id))

    def list(self, **kwargs):
        return asyncio.run(ListDocuments(self.factory).execute(self.tenant_id, **kwargs))


@pytest.mark.req("RN-08")
@pytest.mark.req("RF-IN-01")
@pytest.mark.parametrize("reason", [FailureReason.ENCRYPTED, FailureReason.AI_UNAVAILABLE])
def test_excluir_un_fallido_no_toca_el_historico_ni_la_cola(reason: FailureReason) -> None:
    setup = Setup()
    failed = setup.store(read().fail(reason))

    excluded = setup.exclude(failed)

    assert excluded.status is DocumentStatus.EXCLUDED
    assert excluded.failure is reason
    assert setup.factory.state.documents[failed.id] == excluded
    assert setup.factory.state.historical == {}
    assert setup.factory.state.queued == {}

    reopened = setup.reopen(failed)
    assert reopened == failed
    assert setup.factory.state.documents[failed.id] == failed
    # Reabrir no reintenta: el usuario lo pide aparte si el motivo lo admite.
    assert setup.factory.state.queued == {}


@pytest.mark.req("RN-08")
@pytest.mark.req("RF-IN-02")
def test_excluir_un_descartado_y_reabrirlo_lo_deja_descartado() -> None:
    setup = Setup()
    discarded = setup.store(read().discard_as_other(OtherDocumentKind.COMMUNITY_LETTER))

    excluded = setup.exclude(discarded)
    reopened = setup.reopen(discarded)

    assert excluded.discarded_as is OtherDocumentKind.COMMUNITY_LETTER
    assert reopened == discarded
    assert setup.factory.state.historical == {}


@pytest.mark.req("RN-08")
def test_excluir_un_aprobado_borra_su_historico_y_uno_en_revision_no_lo_tiene() -> None:
    setup = Setup()
    approved, historical = _owned(in_review(), setup.tenant_id).approve(
        historical_id=uuid4(), customer_id=CUSTOMER_ID, at=LATER
    )
    setup.store(approved)
    setup.factory.state.historical[approved.id] = historical
    pending = setup.store(in_review())

    setup.exclude(approved)
    setup.exclude(pending)

    assert setup.factory.state.historical == {}


@pytest.mark.req("RN-08")
def test_lo_que_esta_en_la_cola_no_se_excluye_y_no_cambia_nada() -> None:
    setup = Setup()
    queued = setup.store(uploaded())

    with pytest.raises(InvalidDocumentTransitionError):
        setup.exclude(queued)

    assert setup.factory.state.documents[queued.id] == queued


@pytest.mark.req("RN-10")
@pytest.mark.req("RN-08")
def test_un_fallido_de_otra_cuenta_no_existe() -> None:
    setup = Setup()
    failed = setup.store(read().fail(FailureReason.ENCRYPTED))
    other = TenantId(uuid4())

    with pytest.raises(DocumentNotFoundError):
        setup.exclude(failed, other)
    setup.exclude(failed)
    with pytest.raises(DocumentNotFoundError):
        setup.reopen(failed, other)

    assert setup.factory.state.documents[failed.id].status is DocumentStatus.EXCLUDED


@pytest.mark.req("RF-IN-05")
@pytest.mark.req("RF-IN-06")
def test_el_listado_cuenta_los_motivos_con_las_reglas_del_detalle() -> None:
    setup = Setup()
    suspicious = (SuspiciousContent(SuspiciousContentSource.TEXT, 1),)
    flagged = setup.store(
        read().record_extraction(
            extraction(total="1300.00", amount_due=None),
            suspicious,
            professional_tax_id=PROFESSIONAL,
        )
    )
    ready = setup.store(in_review())
    failed = setup.store(uploaded().fail(FailureReason.TOO_LARGE))

    page = setup.list()

    by_id = {summary.id: summary for summary in page.items}
    assert len(by_id[flagged.id].review_reasons) == len(flagged.review_reasons) >= 2
    assert by_id[flagged.id].review_reasons == flagged.review_reasons
    assert by_id[ready.id].review_reasons == ()
    assert by_id[failed.id].review_reasons == ()


@pytest.mark.req("RF-IN-05")
def test_un_resumen_sin_extraccion_no_tiene_motivos() -> None:
    document = uploaded()
    summary = DocumentSummary(
        document.id,
        document.filename,
        document.status,
        document.kind,
        document.discarded_as,
        document.failure,
        document.uploaded_at,
        document.approved_at,
    )
    assert summary.review_reasons == ()
