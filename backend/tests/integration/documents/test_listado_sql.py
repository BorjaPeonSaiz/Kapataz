"""Listado de la ingesta contra PostgreSQL: orden, páginas con cursor, filtro y cuenta (RF-IN-06).

``SqlSourceDocumentRepository.list_page`` con el rol de la app (sin
BYPASSRLS): solo los documentos de la cuenta fijada, del más reciente al más
antiguo, con el empate de ``uploaded_at`` resuelto por id. Y el plan de la
consulta real: recorre el índice de la migración 0010 hacia atrás, sin ordenar
la tabla ni leer las filas de otras cuentas.
"""

import asyncio
import json
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import event, text

from kapataz.application.ports.documents import DocumentCursor
from kapataz.domain.documents.content_hash import ContentHash
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import DocumentStatus, SourceDocument, TextSource
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from tests.billing_support import SEED_AT, create_account
from tests.documents_support import add_document
from tests.integration.conftest import APP_ROLE, OWNER_ROLE

pytestmark = pytest.mark.req("RF-IN-06")

INDEX = "ix_source_documents_tenant_id_uploaded_at"


def _uploaded(tenant_id, minutes: int) -> SourceDocument:
    return SourceDocument.upload(
        id=SourceDocumentId(uuid4()),
        tenant_id=tenant_id,
        filename=f"Documento {minutes}.pdf",
        content_hash=ContentHash.of(f"%PDF-1.7 {uuid4()}".encode()),
        at=SEED_AT + timedelta(minutes=minutes),
    )


async def _page(factory, tenant_id, **kwargs):
    async with factory() as uow:
        await uow.set_tenant(tenant_id)
        return await uow.documents.list_page(**kwargs)


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_el_listado_va_del_mas_reciente_al_mas_antiguo_por_paginas_y_solo_de_la_cuenta(
    app_factory,
):
    async def scenario():
        tenant_id = await create_account(app_factory)
        other_id = await create_account(app_factory)
        # Dos documentos con la misma hora: el id decide el orden y el cursor.
        documents = [_uploaded(tenant_id, minutes) for minutes in (1, 2, 2, 3, 4)]
        for document in documents:
            await add_document(app_factory, document)
        await add_document(app_factory, _uploaded(other_id, 5))
        read = documents[0].mark_read(TextSource.PDF_TEXT)
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            await uow.documents.save(read)
            await uow.commit()

        pages, after = [], None
        while True:
            page = await _page(app_factory, tenant_id, statuses=None, after=after, limit=2)
            pages.append(page)
            if len(page) < 2:
                break
            after = DocumentCursor(page[-1].uploaded_at, page[-1].id)
        filtered = await _page(
            app_factory,
            tenant_id,
            statuses=frozenset({DocumentStatus.READ, DocumentStatus.FAILED}),
            after=None,
            limit=10,
        )
        foreign = await _page(app_factory, other_id, statuses=None, after=None, limit=10)
        return documents, pages, filtered, foreign

    documents, pages, filtered, foreign = asyncio.run(scenario())

    expected = sorted(documents, key=lambda d: (d.uploaded_at, d.id), reverse=True)
    listed = [summary for page in pages for summary in page]
    assert [summary.id for summary in listed] == [d.id for d in expected]
    assert [len(page) for page in pages] == [2, 2, 1]
    assert [(s.id, s.status) for s in filtered] == [(documents[0].id, DocumentStatus.READ)]
    assert listed[-1].filename == "Documento 1.pdf"
    assert [summary.filename for summary in foreign] == ["Documento 5.pdf"]
    assert not {summary.id for summary in foreign} & {d.id for d in documents}


def test_sin_cuenta_fijada_el_listado_sale_vacio(database, app_factory):
    async def scenario():
        tenant_id = await create_account(app_factory)
        await add_document(app_factory, _uploaded(tenant_id, 1))
        engine = database.engine(APP_ROLE)
        try:
            async with engine.connect() as conn:
                return await conn.scalar(text("SELECT count(*) FROM source_documents"))
        finally:
            await engine.dispose()

    assert asyncio.run(scenario()) == 0


def _plan_nodes(node):
    yield node
    for child in node.get("Plans", ()):
        yield from _plan_nodes(child)


_BULK = text(
    "INSERT INTO source_documents "
    "(id, tenant_id, filename, content_hash, status, uploaded_at) "
    "SELECT gen_random_uuid(), CAST(:tenant AS uuid), 'Documento.pdf', "
    "md5(gen_random_uuid()::text) || md5(gen_random_uuid()::text), 'uploaded', "
    "CAST(:at AS timestamptz) - i * interval '1 minute' "
    "FROM generate_series(1, :rows) AS i"
)


async def _seed_many(database, tenant_ids, rows):
    """``rows`` documentos por cuenta, con el rol de la app, y estadísticas al día."""
    app_engine = database.engine(APP_ROLE)
    try:
        for tenant_id in tenant_ids:
            async with app_engine.begin() as conn:
                await conn.execute(
                    text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)}
                )
                await conn.execute(_BULK, {"tenant": str(tenant_id), "at": SEED_AT, "rows": rows})
    finally:
        await app_engine.dispose()
    owner_engine = database.engine(OWNER_ROLE)
    async with owner_engine.connect() as conn:
        await conn.execute(text("ANALYZE source_documents"))
        await conn.commit()
    await owner_engine.dispose()


async def _page_with(engine, tenant_id, after, limit):
    async with SqlAlchemyUnitOfWorkFactory(engine)() as uow:
        await uow.set_tenant(tenant_id)
        return await uow.documents.list_page(statuses=None, after=after, limit=limit)


async def _explain(engine, tenant_id, statement, parameters):
    async with engine.connect() as conn:
        await conn.execute(
            text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)}
        )
        raw = await conn.get_raw_connection()
        driver = raw.driver_connection
        assert driver is not None
        plan = await driver.fetchval(f"EXPLAIN (FORMAT JSON) {statement}", *parameters)
    # El conector de la app ya decodifica el JSON.
    decoded = json.loads(plan) if isinstance(plan, str) else plan
    return decoded[0]["Plan"]


def test_la_consulta_del_listado_recorre_el_indice_sin_ordenar(database, app_factory):
    """EXPLAIN de la consulta que lanza ``list_page``, con miles de documentos en la tabla."""

    async def scenario():
        tenant_id = await create_account(app_factory)
        other_id = await create_account(app_factory)
        await _seed_many(database, (tenant_id, other_id), 1500)
        # La sentencia y los parámetros tal como salen del repositorio.
        engine = database.engine(APP_ROLE)
        captured: list[tuple[str, object]] = []

        def capture(_conn, _cursor, statement, parameters, _context, _many):
            if "FROM source_documents" in statement:
                captured.append((statement, parameters))

        event.listen(engine.sync_engine, "before_cursor_execute", capture)
        plans = []
        try:
            first = await _page_with(engine, tenant_id, None, 300)
            for cursor in (None, DocumentCursor(first[-1].uploaded_at, first[-1].id)):
                captured.clear()
                await _page_with(engine, tenant_id, cursor, 51)
                [(statement, parameters)] = captured
                plans.append(await _explain(engine, tenant_id, statement, parameters))
        finally:
            await engine.dispose()
        return plans

    for plan in asyncio.run(scenario()):
        nodes = list(_plan_nodes(plan))
        types = [node["Node Type"] for node in nodes]
        assert types[0] == "Limit"
        assert "Sort" not in types
        assert "Seq Scan" not in types
        [scan] = [node for node in nodes if node.get("Index Name") == INDEX]
        assert scan["Scan Direction"] == "Backward"
