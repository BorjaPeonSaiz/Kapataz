"""PostgreSQL real para las pruebas de integración.

Dos formas de configurarlo:

1. **Roles ya creados** (CI, con ``deploy/postgres-init/10-roles.sh``):
   ``TEST_DATABASE_URL`` con el rol de la app (``kapataz_app``),
   ``TEST_DATABASE_MIGRATION_URL`` con el propietario (``kapataz_owner``),
   ``TEST_DATABASE_VOICE_URL`` con el del worker de la voz (``kapataz_voice``) y
   ``TEST_DATABASE_OPERATOR_URL`` con el del operador (``kapataz_operator``),
   sobre la misma base de datos desechable. Al empezar se deja vacía
   (``downgrade base``) y se migra a la última versión.
2. **Solo un superusuario** (local, con un contenedor temporal):
   ``TEST_DATABASE_URL`` con el superusuario. Se crea una base de datos nueva
   por ejecución, con la extensión ``vector``, los roles si faltan, y las
   conexiones adoptan cada rol con
   ``SET ROLE`` al conectar: RLS y permisos se evalúan contra ese rol igual que
   si iniciara sesión con él. Las bases creadas se borran al terminar.

Sin ``TEST_DATABASE_URL`` estas pruebas se saltan (``tests/conftest.py``).
"""

import asyncio
import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import URL, Connection
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from kapataz.infrastructure.persistence.database import to_async_url

OWNER_ROLE = "kapataz_owner"
APP_ROLE = "kapataz_app"
VOICE_ROLE = "kapataz_voice"
OPERATOR_ROLE = "kapataz_operator"
ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"

_CREATE_ROLES = f"""
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{OWNER_ROLE}') THEN
        CREATE ROLE {OWNER_ROLE} NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
        CREATE ROLE {APP_ROLE} NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{VOICE_ROLE}') THEN
        CREATE ROLE {VOICE_ROLE} NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{OPERATOR_ROLE}') THEN
        CREATE ROLE {OPERATOR_ROLE} NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
    END IF;
END
$$;
"""
_CREATE_VECTOR = "CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public"


@dataclass(frozen=True)
class TestDatabase:
    urls: dict[str, URL]
    # True cuando se conecta como superusuario y se adopta el rol con SET ROLE.
    set_role: bool

    def engine(self, role: str, **options: Any) -> AsyncEngine:
        options.setdefault("poolclass", NullPool)
        server_settings = {"application_name": "kapataz-tests"}
        if self.set_role:
            server_settings["role"] = role
        return create_async_engine(
            self.urls[role], connect_args={"server_settings": server_settings}, **options
        )


def _alembic(connection: Connection, action: Callable[[Config], None]) -> None:
    config = Config(str(ALEMBIC_INI))
    config.attributes["connection"] = connection
    config.attributes["configure_logger"] = False
    action(config)


async def run_alembic(database: TestDatabase, action: Callable[[Config], None]) -> None:
    engine = database.engine(OWNER_ROLE)
    async with engine.begin() as connection:
        await connection.run_sync(_alembic, action)
    await engine.dispose()


# La 0019 no se deshace si hay borradores sin destinatario: la 0018 no los
# admite y la migración no se lo inventa. Una base de pruebas reutilizada los
# tiene de otras pruebas; antes de volver a la base vacía se quitan.
_DROP_DRAFTS_WITHOUT_RECIPIENT = text(
    """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'public'
               AND table_name = 'quote_versions' AND column_name = 'sent_at') THEN
        DELETE FROM public.quote_versions WHERE recipient_type IS NULL AND sent_at IS NULL;
    END IF;
END
$$
"""
)


# La 0021 tampoco se deshace con datos de facturación que la 0020 no sabe
# guardar (KZF00). Solo aquí, en la base desechable de las pruebas, se quitan
# con los triggers de inmutabilidad desactivados mientras dura la limpieza.
_DROP_BILLING_OF_0021 = text(
    """
DO $$
DECLARE
    tbl text;
BEGIN
    IF to_regclass('public.payment_voids') IS NOT NULL THEN
        FOREACH tbl IN ARRAY ARRAY['audit_events', 'invoices', 'quote_versions', 'payments',
                                   'payment_voids'] LOOP
            EXECUTE format('ALTER TABLE public.%I DISABLE TRIGGER USER', tbl);
        END LOOP;
        DELETE FROM public.payment_voids;
        DELETE FROM public.payments WHERE kind <> 'payment';
        DELETE FROM public.audit_events WHERE event_type NOT LIKE 'quote%'
            OR event_type = 'quote_billing_closed';
        UPDATE public.invoices SET recipient_type = 'private'
            WHERE recipient_type = 'rented_dwelling';
        UPDATE public.quote_versions SET recipient_type = 'private'
            WHERE recipient_type = 'rented_dwelling';
        FOREACH tbl IN ARRAY ARRAY['audit_events', 'invoices', 'quote_versions', 'payments',
                                   'payment_voids'] LOOP
            EXECUTE format('ALTER TABLE public.%I ENABLE TRIGGER USER', tbl);
        END LOOP;
    END IF;
END
$$
"""
)


# Lo mismo con la 0023: la 0022 no sabe qué línea corrige cada una ni guarda el
# destinatario del borrador de una rectificativa de un presupuesto.
_DROP_BILLING_OF_0023 = text(
    """
DO $$
BEGIN
    IF to_regclass('public.ix_invoice_lines_rectified') IS NOT NULL THEN
        ALTER TABLE public.invoice_lines DISABLE TRIGGER USER;
        UPDATE public.invoice_lines SET rectified_invoice_id = NULL, rectified_position = NULL
            WHERE rectified_invoice_id IS NOT NULL;
        ALTER TABLE public.invoice_lines ENABLE TRIGGER USER;
        ALTER TABLE public.invoices DISABLE TRIGGER USER;
        UPDATE public.invoices SET recipient_type = NULL, dwelling_over_two_years = NULL
            WHERE status = 'draft' AND quote_version_id IS NOT NULL;
        ALTER TABLE public.invoices ENABLE TRIGGER USER;
    END IF;
END
$$
"""
)


# Y con la 0025: la 0024 no sabe con qué cantidad queda una línea corregida. Va
# antes que la de la 0023, porque sin la línea que corrige no puede haber cantidad.
_DROP_BILLING_OF_0025 = text(
    """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_constraint
               WHERE conname = 'ck_invoice_lines_corrected_quantity') THEN
        ALTER TABLE public.invoice_lines DISABLE TRIGGER USER;
        UPDATE public.invoice_lines SET corrected_quantity = NULL
            WHERE corrected_quantity IS NOT NULL;
        ALTER TABLE public.invoice_lines ENABLE TRIGGER USER;
    END IF;
END
$$
"""
)


# Y con la 0029: no se deshace con un documento de fotos sin leer (sus fotos
# aún no son un PDF).
_FAIL_UNREAD_PHOTOS_OF_0029 = text(
    """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_source_documents_origin') THEN
        UPDATE public.source_documents SET status = 'failed', failure = 'photo_invalid'
            WHERE origin = 'photo' AND status = 'uploaded';
    END IF;
END
$$
"""
)


# Y con la 0030: el esquema anterior no admite documentos de proveedor. Con cada
# uno se van sus extracciones y su compra.
_DROP_SUPPLIER_DOCUMENTS_OF_0030 = text(
    """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_constraint
               WHERE conname = 'ck_source_documents_issuer_doubt') THEN
        DELETE FROM public.source_documents d WHERE d.kind LIKE '%\\_proveedor'
            OR EXISTS (SELECT 1 FROM public.extractions e
                       WHERE e.source_document_id = d.id AND e.kind LIKE '%\\_proveedor');
    END IF;
END
$$
"""
)


# Y con la 0038: no se deshace con carpetas de cuentas borradas pendientes.
_DROP_FILE_PURGES_OF_0038 = text(
    """
DO $$
BEGIN
    IF to_regclass('public.account_file_purges') IS NOT NULL THEN
        DELETE FROM public.account_file_purges;
    END IF;
END
$$
"""
)


# Ni la 0039, con una demostración a medio cargar.
_FINISH_DEMO_LOADS_OF_0039 = text(
    """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'public'
               AND table_name = 'tenants' AND column_name = 'demo_loading_since') THEN
        UPDATE public.tenants SET demo_loading_since = NULL;
    END IF;
END
$$
"""
)


async def _downgrade_to_base(database: TestDatabase) -> None:
    engine = database.engine(OWNER_ROLE)
    async with engine.begin() as connection:
        await connection.execute(_FINISH_DEMO_LOADS_OF_0039)
        await connection.execute(_DROP_FILE_PURGES_OF_0038)
        await connection.execute(_DROP_SUPPLIER_DOCUMENTS_OF_0030)
        await connection.execute(_FAIL_UNREAD_PHOTOS_OF_0029)
        await connection.execute(_DROP_DRAFTS_WITHOUT_RECIPIENT)
        await connection.execute(_DROP_BILLING_OF_0021)
        await connection.execute(_DROP_BILLING_OF_0025)
        await connection.execute(_DROP_BILLING_OF_0023)
    await engine.dispose()
    await run_alembic(database, lambda config: command.downgrade(config, "base"))


def _reset_to_head(database: TestDatabase) -> None:
    asyncio.run(_downgrade_to_base(database))
    asyncio.run(run_alembic(database, lambda config: command.upgrade(config, "head")))


async def _admin(url: URL, *statements: str) -> None:
    engine = create_async_engine(url, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    async with engine.connect() as connection:
        for statement in statements:
            await connection.execute(text(statement))
    await engine.dispose()


@pytest.fixture(scope="session")
def create_database() -> Iterator[Callable[[], TestDatabase]]:
    """Devuelve una base de datos vacía, sin migrar."""
    raw_url = os.environ.get("TEST_DATABASE_URL")
    assert raw_url, "TEST_DATABASE_URL"
    raw_migration_url = os.environ.get("TEST_DATABASE_MIGRATION_URL")

    if raw_migration_url:
        # Sin ella fallarían la migración 0027 y las pruebas del worker de la voz.
        raw_voice_url = os.environ.get("TEST_DATABASE_VOICE_URL")
        assert raw_voice_url, "TEST_DATABASE_VOICE_URL (rol kapataz_voice)"
        raw_operator_url = os.environ.get("TEST_DATABASE_OPERATOR_URL")
        assert raw_operator_url, "TEST_DATABASE_OPERATOR_URL (rol kapataz_operator)"
        fixed = TestDatabase(
            urls={
                APP_ROLE: to_async_url(raw_url),
                OWNER_ROLE: to_async_url(raw_migration_url),
                VOICE_ROLE: to_async_url(raw_voice_url),
                OPERATOR_ROLE: to_async_url(raw_operator_url),
            },
            set_role=False,
        )

        def reuse() -> TestDatabase:
            asyncio.run(_downgrade_to_base(fixed))
            return fixed

        yield reuse
        return

    server_url = to_async_url(raw_url)
    created: list[str] = []

    def create() -> TestDatabase:
        name = f"kapataz_test_{uuid4().hex[:10]}"
        asyncio.run(_admin(server_url, _CREATE_ROLES, f"CREATE DATABASE {name} OWNER {OWNER_ROLE}"))
        created.append(name)
        url = server_url.set(database=name)
        # pgvector no es de confianza: la crea el superusuario, como
        # deploy/postgres-init/10-roles.sh, y la migración 0015 solo comprueba
        # que existe.
        asyncio.run(_admin(url, _CREATE_VECTOR))
        roles = (APP_ROLE, OWNER_ROLE, VOICE_ROLE, OPERATOR_ROLE)
        return TestDatabase(urls=dict.fromkeys(roles, url), set_role=True)

    yield create
    for name in created:
        asyncio.run(_admin(server_url, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))


@pytest.fixture(scope="session")
def database(create_database: Callable[[], TestDatabase]) -> TestDatabase:
    """Base de datos compartida, vacía y migrada a la última versión.

    Con el registro abierto, que nace cerrado (RN-13): casi todas las pruebas de la
    API empiezan registrándose.
    """
    db = create_database()
    _reset_to_head(db)
    asyncio.run(_open_registration(db))
    return db


async def _open_registration(database: TestDatabase) -> None:
    engine = database.engine(OWNER_ROLE)
    async with engine.begin() as connection:
        await connection.execute(text("UPDATE platform_settings SET registration_open = true"))
    await engine.dispose()
