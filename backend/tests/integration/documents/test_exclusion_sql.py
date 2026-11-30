"""Excluir fallidos y descartados contra PostgreSQL (RN-08; Borja, 25/11/2026; migración 0011).

El repositorio guarda y relee un excluido con lo que traía (su fallo o su
descarte) y reabrirlo lo devuelve a ese estado. Los ``CHECK`` de la 0011
repiten los invariantes de ``SourceDocument``: un excluido conserva una sola
cosa de su origen, y fuera de ``excluded`` el motivo de fallo o de descarte va
solo con su estado. Ni el propietario se los salta.
"""

import asyncio

import pytest

from kapataz.domain.documents.source_document import (
    DocumentStatus,
    FailureReason,
    OtherDocumentKind,
    SourceDocument,
    TextSource,
)
from tests.billing_support import create_account
from tests.documents_support import add_document, add_in_review, new_document
from tests.integration.conftest import OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.integration.persistence.sql_support import attempt

pytestmark = pytest.mark.req("RN-08")


async def _save(factory, document: SourceDocument) -> SourceDocument:
    async with factory() as uow:
        await uow.set_tenant(document.tenant_id)
        await uow.documents.save(document)
        await uow.commit()
    return document


async def _get(factory, document: SourceDocument) -> SourceDocument | None:
    async with factory() as uow:
        await uow.set_tenant(document.tenant_id)
        return await uow.documents.get(document.id)


def _historical_count(database, document: SourceDocument) -> int:
    [(count,)] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT (SELECT count(*) FROM historical_invoices WHERE source_document_id = :d)"
        " + (SELECT count(*) FROM historical_quotes WHERE source_document_id = :d)",
        {"d": document.id},
    )
    return int(count)


@pytest.mark.req("RF-IN-01")
@pytest.mark.parametrize("read_first", [False, True], ids=["sin_leer", "leido"])
def test_un_fallido_excluido_se_guarda_y_al_reabrirlo_vuelve_a_fallido(
    database, app_factory, *, read_first
):
    async def scenario():
        tenant_id = await create_account(app_factory)
        document = await add_document(app_factory, new_document(tenant_id))
        if read_first:
            document = await _save(app_factory, document.mark_read(TextSource.OCR))
        failed = await _save(app_factory, document.fail(FailureReason.ENCRYPTED))
        excluded = await _save(app_factory, failed.exclude())
        stored_excluded = await _get(app_factory, failed)
        reopened = await _save(app_factory, excluded.reopen())
        return failed, excluded, stored_excluded, reopened, await _get(app_factory, failed)

    failed, excluded, stored_excluded, reopened, stored_reopened = asyncio.run(scenario())

    assert stored_excluded == excluded
    assert stored_excluded is not None
    assert stored_excluded.failure is FailureReason.ENCRYPTED
    assert stored_reopened == reopened == failed
    assert _historical_count(database, failed) == 0


@pytest.mark.req("RF-IN-02")
def test_un_descartado_excluido_se_guarda_y_al_reabrirlo_vuelve_a_descartado(database, app_factory):
    async def scenario():
        tenant_id = await create_account(app_factory)
        document = await add_document(app_factory, new_document(tenant_id))
        read = await _save(app_factory, document.mark_read(TextSource.PDF_TEXT))
        discarded = await _save(app_factory, read.discard_as_other(OtherDocumentKind.WORK_REPORT))
        excluded = await _save(app_factory, discarded.exclude())
        stored_excluded = await _get(app_factory, discarded)
        await _save(app_factory, excluded.reopen())
        return discarded, excluded, stored_excluded, await _get(app_factory, discarded)

    discarded, excluded, stored_excluded, stored_reopened = asyncio.run(scenario())

    assert stored_excluded == excluded
    assert stored_reopened == discarded
    assert _historical_count(database, discarded) == 0


# Cada cambio deja una fila que el dominio no admite.
_IMPOSSIBLE = {
    "excluido_sin_origen": (
        "failed",
        "UPDATE source_documents SET status = 'excluded', failure = NULL WHERE id = :d",
    ),
    "excluido_con_fallo_y_descarte": (
        "failed",
        (
            "UPDATE source_documents SET status = 'excluded', discarded_as = 'desconocido', "
            "kind = 'otro' WHERE id = :d"
        ),
    ),
    "excluido_con_extraccion_y_fallo": (
        "ready",
        "UPDATE source_documents SET status = 'excluded', failure = 'internal' WHERE id = :d",
    ),
    "en_revision_con_fallo": (
        "ready",
        "UPDATE source_documents SET failure = 'internal' WHERE id = :d",
    ),
    "fallido_con_extraccion_de_otro_estado": (
        "ready",
        "UPDATE source_documents SET status = 'failed', failure = 'internal' WHERE id = :d",
    ),
    "descartado_sin_motivo": (
        "discarded",
        "UPDATE source_documents SET discarded_as = NULL, kind = NULL WHERE id = :d",
    ),
    "descartado_excluido_sin_texto": (
        "discarded",
        "UPDATE source_documents SET status = 'excluded', text_source = NULL WHERE id = :d",
    ),
    "leido_con_descarte": (
        "read",
        "UPDATE source_documents SET discarded_as = 'desconocido', kind = 'otro' WHERE id = :d",
    ),
}


async def _document_in(factory, tenant_id, status: str) -> SourceDocument:
    if status == "ready":
        return await add_in_review(factory, tenant_id)
    document = await add_document(factory, new_document(tenant_id))
    if status == "failed":
        return await _save(factory, document.fail(FailureReason.ENCRYPTED))
    read = await _save(factory, document.mark_read(TextSource.PDF_TEXT))
    if status == "discarded":
        return await _save(factory, read.discard_as_other(OtherDocumentKind.UNKNOWN))
    return read


@pytest.mark.parametrize("case", list(_IMPOSSIBLE))
def test_la_base_de_datos_rechaza_los_estados_imposibles(database, app_factory, case):
    status, statement = _IMPOSSIBLE[case]

    async def scenario():
        tenant_id = await create_account(app_factory)
        return await _document_in(app_factory, tenant_id, status)

    document = asyncio.run(scenario())
    assert document.status is DocumentStatus(status)

    rejected = attempt(database, OWNER_ROLE, [(statement, {"d": document.id})])

    assert rejected is not None
    assert rejected.sqlstate == "23514", rejected
