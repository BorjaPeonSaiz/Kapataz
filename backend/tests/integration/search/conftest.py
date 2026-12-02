"""Pruebas de la búsqueda híbrida contra PostgreSQL real (ADR-007, migración 0015).

En la fase 2.1 del Bloque 5 prueban las tablas ``chunks`` y
``chunk_embeddings``; la fase 2.2 añade ``HybridPostgresSearch`` y el indexado.
Cada prueba crea sus cuentas en la base de datos compartida de la sesión.
"""

import asyncio
from collections.abc import Callable, Iterator

import pytest

from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.source_document import SourceDocument
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from tests.billing_support import add_customer, create_account
from tests.documents_support import Historical, add_approved
from tests.integration.conftest import APP_ROLE, TestDatabase

type Approve = Callable[..., tuple[SourceDocument, Historical]]


@pytest.fixture
def app_factory(database: TestDatabase) -> Iterator[SqlAlchemyUnitOfWorkFactory]:
    """Unidad de trabajo real con el rol de la app (sin BYPASSRLS)."""
    engine = database.engine(APP_ROLE)
    yield SqlAlchemyUnitOfWorkFactory(engine)
    asyncio.run(engine.dispose())


@pytest.fixture
def approve(app_factory: SqlAlchemyUnitOfWorkFactory) -> Approve:
    """Documento aprobado con su histórico en una cuenta nueva, o en la de ``like``."""

    def create(
        kind: DocumentKind = DocumentKind.INVOICE, *, like: Historical | None = None
    ) -> tuple[SourceDocument, Historical]:
        if like is None:
            tenant_id = asyncio.run(create_account(app_factory))
            customer_id = asyncio.run(add_customer(app_factory, tenant_id))
        else:
            tenant_id, customer_id = like.tenant_id, like.customer_id
        return asyncio.run(add_approved(app_factory, tenant_id, customer_id, kind))

    return create
