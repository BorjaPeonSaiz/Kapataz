"""RN-12 en la ingesta: sin suscripción activa se ven los documentos, pero no se cambia nada.

Corregir, aprobar, excluir, reabrir, reintentar, rescatar y borrar responden
``SubscriptionInactiveError`` antes de abrir la transacción: el documento, el
histórico, los clientes y la cola quedan como estaban. Cada caso se repite con
la suscripción activa para comprobar que el rechazo viene de RN-12 y no del
estado del documento. Importar se prueba en ``test_import_document.py`` y por
la API.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from uuid import uuid4

import pytest

from kapataz.application.use_cases.documents.approve_document import ApproveDocument
from kapataz.application.use_cases.documents.correct_extraction import (
    CorrectExtraction,
    ExtractionCorrection,
    PartyCorrection,
)
from kapataz.application.use_cases.documents.delete_document import DeleteDocument
from kapataz.application.use_cases.documents.exclude_document import ExcludeDocument
from kapataz.application.use_cases.documents.reclassify_document import ReclassifyDocument
from kapataz.application.use_cases.documents.reopen_document import ReopenDocument
from kapataz.application.use_cases.documents.retry_document import RetryDocument
from kapataz.domain.accounts.errors import SubscriptionInactiveError
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.source_document import (
    FailureReason,
    OtherDocumentKind,
    SourceDocument,
)
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.billing_support import save_issuer
from tests.fakes.file_storage import MemoryFileStorage
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.unit.domain.document_factories import LATER, in_review, read

type Run = Callable[
    [MemoryUnitOfWorkFactory, FakeSubscriptions, TenantId, SourceDocument],
    Awaitable[SourceDocument | None],
]


async def _awaited[T](awaitable: Awaitable[T]) -> T:
    return await awaitable


@dataclass(frozen=True)
class Case:
    document: Callable[[], SourceDocument]
    run: Run


async def _correct(factory, subscriptions, tenant_id, document):
    use_case = CorrectExtraction(factory, FrozenClock(LATER), subscriptions)
    correction = ExtractionCorrection(issuer=PartyCorrection(), customer=PartyCorrection())
    return await use_case.execute(tenant_id, document.id, correction)


async def _approve(factory, subscriptions, tenant_id, document):
    use_case = ApproveDocument(factory, FrozenClock(LATER), subscriptions)
    return await use_case.execute(tenant_id, document.id)


async def _exclude(factory, subscriptions, tenant_id, document):
    return await ExcludeDocument(factory, subscriptions).execute(tenant_id, document.id)


async def _reopen(factory, subscriptions, tenant_id, document):
    return await ReopenDocument(factory, subscriptions).execute(tenant_id, document.id)


async def _retry(factory, subscriptions, tenant_id, document):
    return await RetryDocument(factory, subscriptions).execute(tenant_id, document.id)


async def _reclassify(factory, subscriptions, tenant_id, document):
    use_case = ReclassifyDocument(factory, subscriptions)
    return await use_case.execute(tenant_id, document.id, DocumentKind.INVOICE)


async def _delete(factory, subscriptions, tenant_id, document):
    use_case = DeleteDocument(factory, MemoryFileStorage(), subscriptions)
    await use_case.execute(tenant_id, document.id)


CASES = [
    pytest.param(
        Case(in_review, _correct),
        id="corregir",
        marks=[pytest.mark.req("RF-IN-06")],
    ),
    pytest.param(
        Case(in_review, _approve),
        id="aprobar",
        marks=[pytest.mark.req("RF-IN-06"), pytest.mark.req("RN-08")],
    ),
    pytest.param(
        Case(in_review, _exclude),
        id="excluir",
        marks=[pytest.mark.req("RN-08")],
    ),
    pytest.param(
        Case(lambda: in_review().exclude(), _reopen),
        id="reabrir",
        marks=[pytest.mark.req("RF-IN-06"), pytest.mark.req("RN-08")],
    ),
    pytest.param(
        Case(lambda: read().fail(FailureReason.AI_UNAVAILABLE), _retry),
        id="reintentar",
        marks=[pytest.mark.req("RF-IN-01")],
    ),
    pytest.param(
        Case(lambda: read().discard_as_other(OtherDocumentKind.COMMUNITY_LETTER), _reclassify),
        id="rescatar",
        marks=[pytest.mark.req("RF-IN-02")],
    ),
    pytest.param(
        Case(lambda: read().fail(FailureReason.ENCRYPTED), _delete),
        id="borrar",
        marks=[pytest.mark.req("RN-08")],
    ),
]


@pytest.mark.req("RN-12")
@pytest.mark.parametrize("case", CASES)
def test_sin_suscripcion_no_se_cambia_ningun_documento(case: Case) -> None:
    factory = MemoryUnitOfWorkFactory()
    tenant_id = TenantId(uuid4())
    # Con «Mis datos»: sin NIF, todo documento es de emisor dudoso (RN-14).
    asyncio.run(save_issuer(factory, tenant_id))
    document = replace(case.document(), tenant_id=tenant_id)
    factory.state.documents[document.id] = document
    before = factory.state.copy()
    inactive = FakeSubscriptions()
    inactive.deactivate(tenant_id)

    with pytest.raises(SubscriptionInactiveError):
        asyncio.run(_awaited(case.run(factory, inactive, tenant_id, document)))

    assert factory.state == before
    # Con la suscripción activa, lo mismo sale bien: el rechazo era por RN-12.
    changed = asyncio.run(_awaited(case.run(factory, FakeSubscriptions(), tenant_id, document)))
    # Borrado, ya no está: ``None`` en los dos lados.
    assert factory.state.documents.get(document.id) == changed != document


@pytest.mark.req("RN-12")
@pytest.mark.req("RN-10")
def test_la_suscripcion_inactiva_de_una_cuenta_no_frena_a_otra() -> None:
    factory = MemoryUnitOfWorkFactory()
    tenant_id = TenantId(uuid4())
    document = replace(in_review(), tenant_id=tenant_id)
    factory.state.documents[document.id] = document
    subscriptions = FakeSubscriptions()
    subscriptions.deactivate(TenantId(uuid4()))

    excluded = asyncio.run(_exclude(factory, subscriptions, tenant_id, document))

    assert factory.state.documents[document.id] == excluded
