"""Pruebas de la ingesta y del histórico contra PostgreSQL real (ADR-017).

Cada prueba crea sus cuentas en la base de datos compartida de la sesión.
"""

import asyncio
from collections.abc import Iterator

import pytest

from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from tests.integration.conftest import APP_ROLE, TestDatabase


@pytest.fixture
def app_factory(database: TestDatabase) -> Iterator[SqlAlchemyUnitOfWorkFactory]:
    """Unidad de trabajo real con el rol de la app (sin BYPASSRLS)."""
    engine = database.engine(APP_ROLE)
    yield SqlAlchemyUnitOfWorkFactory(engine)
    asyncio.run(engine.dispose())
