"""PostgresDocumentChangeFeed contra el ``NOTIFY`` real de la migración 0005 (ADR-026, RN-10).

Una conexión escucha el canal y reparte cada aviso solo a las suscripciones
de su cuenta. Si esa conexión se corta, las suscripciones reciben ``lost``
(hay que releer el listado) y la siguiente espera vuelve a escuchar.
"""

import asyncio

import pytest

from kapataz.domain.documents.source_document import TextSource
from kapataz.infrastructure.persistence.document_changes import PostgresDocumentChangeFeed
from tests.billing_support import create_account
from tests.documents_support import add_document, new_document
from tests.integration.conftest import APP_ROLE

pytestmark = pytest.mark.req("RF-IN-01")

WAIT = 5.0


async def _changes_until(subscription, predicate):
    """Junta avisos hasta que ``predicate`` se cumple o pasa ``WAIT``."""
    ids: set[object] = set()
    lost = False
    loop = asyncio.get_running_loop()
    deadline = loop.time() + WAIT
    while not predicate(ids, lost) and (remaining := deadline - loop.time()) > 0:
        changes = await subscription.next_changes(remaining)
        ids |= changes.document_ids
        lost = lost or changes.lost
    return ids, lost


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_cada_suscripcion_recibe_solo_los_avisos_de_su_cuenta(database, app_factory):
    async def scenario():
        tenant_id = await create_account(app_factory)
        other_id = await create_account(app_factory)
        engine = database.engine(APP_ROLE)
        feed = PostgresDocumentChangeFeed(engine)
        try:
            async with (
                feed.subscribe(tenant_id) as mine,
                feed.subscribe(other_id) as theirs,
            ):
                document = await add_document(app_factory, new_document(tenant_id))
                async with app_factory() as uow:
                    await uow.set_tenant(tenant_id)
                    await uow.documents.save(document.mark_read(TextSource.PDF_TEXT))
                    await uow.commit()
                received = await _changes_until(mine, lambda ids, _lost: document.id in ids)
                # Lo que llegara a la otra cuenta ya habría llegado: mismo aviso.
                leaked = await theirs.next_changes(0.3)
                listening = feed.is_listening()
        finally:
            await feed.aclose()
            await engine.dispose()
        return document.id, received, leaked, listening, feed.is_listening()

    document_id, (ids, lost), leaked, listening, after_close = asyncio.run(scenario())

    assert ids == {document_id}
    assert not lost
    assert leaked.is_empty
    assert listening
    assert not after_close


def test_si_se_corta_la_escucha_avisa_de_la_perdida_y_vuelve_a_escuchar(database, app_factory):
    async def scenario():
        tenant_id = await create_account(app_factory)
        engine = database.engine(APP_ROLE)
        feed = PostgresDocumentChangeFeed(engine)
        try:
            async with feed.subscribe(tenant_id) as subscription:
                # La conexión que escucha se cae (reinicio de PostgreSQL, red...).
                feed._driver.terminate()
                _, cut = await _changes_until(subscription, lambda _ids, lost: lost)
                # Lo que cambia sin nadie escuchando no llega como aviso...
                await add_document(app_factory, new_document(tenant_id))
                # ...pero la espera siguiente vuelve a escuchar y pide releer.
                gap_ids, gap_lost = await _changes_until(subscription, lambda _ids, lost: lost)
                document = await add_document(app_factory, new_document(tenant_id))
                ids, _ = await _changes_until(subscription, lambda ids, _lost: document.id in ids)
        finally:
            await feed.aclose()
            await engine.dispose()
        return document.id, cut, gap_ids, gap_lost, ids

    document_id, cut, gap_ids, gap_lost, ids = asyncio.run(scenario())

    assert cut
    assert gap_lost
    assert gap_ids == set()
    assert ids == {document_id}


def test_una_suscripcion_desbordada_pide_releer_en_vez_de_acumular(database, app_factory):
    async def scenario():
        tenant_id = await create_account(app_factory)
        engine = database.engine(APP_ROLE)
        feed = PostgresDocumentChangeFeed(engine, max_pending=2)
        try:
            async with feed.subscribe(tenant_id) as subscription:
                for _ in range(5):
                    await add_document(app_factory, new_document(tenant_id))
                # Nadie lee mientras llegan: se acumulan en la suscripción.
                await asyncio.sleep(0.5)
                return await _changes_until(subscription, lambda _ids, lost: lost)
        finally:
            await feed.aclose()
            await engine.dispose()

    ids, lost = asyncio.run(scenario())

    assert lost
    assert len(ids) <= 2
