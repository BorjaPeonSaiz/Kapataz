"""Carga el modo demostración de una cuenta con un profesional sintético (RF-CF-04, ADR-020).

Uso, desde ``backend/``::

    uv run python tools/seed_demo.py --account ana@example.com --trade electricista
    uv run python tools/seed_demo.py --account-id <uuid de la cuenta> --trade albanil
    uv run python tools/seed_demo.py --account-id <uuid> --trade albanil --seed 7 --without-history

La cuenta se elige por el email de su usuario (``--account``) o por su id
(``--account-id``), uno de los dos. El id evita dejar un email en el historial
de la consola.

Crea el espacio de demostración de la cuenta (``tenants.kind = 'demo'``, con
``parent_tenant_id`` apuntando a ella) y carga en él, con el dominio y los
repositorios de la app, el profesional, sus clientes, su catálogo y sus
presupuestos, tal como los produce ``synthetic.build.build_dataset(seed)``.

El histórico llega como documentos importados (RF-IN-09, ADR-017), con sus
PDF de ``samples/`` guardados en ``UPLOADS_DIR`` y lo impreso de la verdad de
referencia de ``evals/extraction`` (``demo_history``). Las facturas que
cuadran entran aprobadas; las de errores sembrados, en revisión con los
motivos que calcula el dominio; los documentos de un proveedor, como compras
con su proveedor (RF-CM-01, RN-14), también las ofertas del lote de compras, y
los «otros», descartados. La app carga lo mismo desde sus propios datos
(``demo_export``), con la misma conversión al dominio. No se llama a
ninguna IA. Los PDF son de la semilla de ``manifest.json``: con otra semilla,
``--without-history``.

Además, la facturación de ejemplo de ``demo_billing`` (Borja, 08/12/2026):
dos presupuestos enviados sin respuesta, que entran como borradores con el
resto y, después de cargar, se envían con el caso de uso de la app
(``SendQuote``, con su evento en el registro y como el usuario de la cuenta);
después, cuatro facturas emitidas con ``IssueInvoice``, cada una
en su transacción y con su registro de facturación encadenado, y sus cobros
(``check_payment``, RN-F-10). Cada emisión usa un reloj fijo en la fecha que
le da ``demo_billing``, no la hora del sistema: así la demo es la misma se
cargue cuando se cargue. Los registros no se envían a ningún sitio
(``NullBillingRecordSubmission``).

Después de cargar, la orden deja la demo **indexada** para la búsqueda
(ADR-007): indexa los aprobados y los presupuestos enviados aquí mismo, con el
modelo de ``EMBEDDINGS_MODEL`` (sin él, solo el texto), como ``kapataz-admin
reindex``. La carga también encola su indexado, como toda aprobación y todo
envío; si el worker lo procesa después, vuelve a escribir lo mismo.

- Se conecta con ``DATABASE_URL``, que tiene que ser el rol de la app
  (``kapataz_app``): cada escritura pasa por RLS con la cuenta fijada en la
  transacción, así que nada puede caer en otra cuenta. Antes de cargar nada
  comprueba el rol conectado y se niega si es superusuario, tiene BYPASSRLS o
  tiene los privilegios del propietario de las tablas: con él, RLS no filtra.
  La comprobación mira ``current_user``, no ``session_user``: un superusuario
  que entra y hace ``SET ROLE kapataz_app`` antes la pasa. Se acepta: es una
  herramienta de operador, y quien tiene un superusuario no necesita
  engañarla para saltarse RLS.
- La carga, en una sola transacción: o se carga todo o nada. La emisión va
  después, una transacción por factura, como en la app (una sola emisión por
  transacción, ``docs/pendientes.md``). Si falla, el espacio queda cargado
  sin toda su facturación y la orden sale con error: hay que vaciarlo
  (``EmptyDemoSpace``) antes de repetirla.
- Si la cuenta ya tiene espacio de demostración, falla sin escribir nada.
- Los ficheros del histórico se guardan antes de confirmar y se borran si la
  carga falla.
- Solo muestra ids y conteos: ni nombres ni NIF, aunque sean sintéticos
  (ADR-015). Un error de base de datos sale con un mensaje fijo, sin traza ni
  ``DETAIL``, que podrían llevar datos.

Códigos de salida:

- 0: espacio creado y cargado;
- 1: la cuenta no existe, ya tiene espacio, el email no es válido, el rol
  conectado no es seguro (superusuario, BYPASSRLS o propietario), la
  configuración no es válida, falta el histórico de ejemplo o no es el de
  ``manifest.json``, la facturación de ejemplo no se ha emitido como se
  esperaba, o ha fallado la base de datos o la conexión;
- 2: los argumentos no son válidos (los rechaza ``argparse``).
"""

import argparse
import asyncio
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from functools import partial
from typing import Protocol
from uuid import UUID

import asyncpg
import structlog
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from demo_export import demo_data
from demo_history import (
    PURCHASES_DIR,
    DemoDataError,
    HistoryDocument,
    load_history,
    manifest_seed,
)
from kapataz.application.ports.file_storage import FileStoragePort
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.purchases import PurchaseUnitOfWorkFactory
from kapataz.application.use_cases.admin.load_demo_space_for_account import (
    LoadDemoSpaceForAccount,
)
from kapataz.application.use_cases.admin.load_demo_space_for_account_id import (
    LoadDemoSpaceForAccountId,
)
from kapataz.application.use_cases.admin.reindex_account import ReindexAccount, ReindexReport
from kapataz.application.use_cases.demo_space import (
    DemoContent,
    DemoContentBuilder,
    LoadedDemoSpace,
)
from kapataz.application.use_cases.demo_space_billing import DemoBiller, DemoBillingError
from kapataz.application.use_cases.search.index_document import IndexHistoricalDocument
from kapataz.application.use_cases.search.index_quote import IndexQuote
from kapataz.bootstrap import build_embeddings
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.billing.billing_record import SystemInfo
from kapataz.domain.clock import Clock
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.errors import DomainError
from kapataz.infrastructure.clock import SystemClock
from kapataz.infrastructure.demo.content import demo_content as content_of
from kapataz.infrastructure.fiscal.null_submission import NullBillingRecordSubmission
from kapataz.infrastructure.logging.setup import configure_logging
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from kapataz.infrastructure.persistence.database import create_engine
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from kapataz.infrastructure.settings import Settings
from kapataz.infrastructure.storage.local_file_storage import LocalFileStorage
from synthetic.build import DEFAULT_SEED, build_dataset
from synthetic.model import ProfessionalDataset, Trade
from synthetic.people import SYSTEM_PRODUCER_TAX_ID

EXIT_OK = 0
EXIT_ERROR = 1

FAILED = "No se han cargado los datos de ejemplo"
DATABASE_FAILED = (
    f"{FAILED}: ha fallado la base de datos o la conexión. Revisa DATABASE_URL y que "
    "PostgreSQL esté en marcha.\n"
)

# Errores de base de datos o de conexión. asyncpg puede lanzar los suyos sin
# envolver al conectar; OSError cubre la conexión rechazada y el tiempo agotado.
_DATABASE_ERRORS = (SQLAlchemyError, asyncpg.PostgresError, asyncpg.InterfaceError, OSError)

_log = structlog.get_logger("seed_demo")


def demo_content(
    data: ProfessionalDataset,
    tenant_id: TenantId,
    *,
    since: date,
    history: Sequence[HistoryDocument] = (),
) -> DemoContent:
    """El contenido que carga la app, con el dataset de cualquier semilla."""
    return content_of(demo_data(data, since=since), tenant_id, history)


def content_builder(
    data: ProfessionalDataset, *, since: date, history: Sequence[HistoryDocument] = ()
) -> DemoContentBuilder:
    return partial(demo_content, data, since=since, history=history)


async def seed_demo(
    uow_factory: PurchaseUnitOfWorkFactory,
    clock: Clock,
    *,
    account: str | TenantId,
    trade: Trade,
    seed: int = DEFAULT_SEED,
    history: Sequence[HistoryDocument] = (),
    storage: FileStoragePort | None = None,
) -> LoadedDemoSpace:
    """Crea y llena el espacio de la cuenta (su email o su id), en una transacción.

    El dataset y el histórico (``history``, cuyos PDF se guardan en
    ``storage``) se preparan antes de abrir la transacción, para que dure poco.
    """
    dataset = build_dataset(seed)
    data = dataset.professional(trade)
    build = content_builder(data, since=dataset.period_start, history=history)
    if isinstance(account, UUID):
        use_case = LoadDemoSpaceForAccountId(uow_factory, clock, storage=storage)
        loaded = await use_case.execute(account, build)
    else:
        loaded = await LoadDemoSpaceForAccount(uow_factory, clock, storage=storage).execute(
            account, build
        )
    user_id = await demo_user(uow_factory, loaded)
    biller = DemoBiller(
        uow_factory=uow_factory,
        subscriptions=FakeSubscriptions(),
        submission=NullBillingRecordSubmission(),
        system=DEMO_SYSTEM,
    )
    await biller.bill(loaded.demo_tenant_id, user_id, loaded.billing)
    return loaded


async def demo_user(uow_factory: UnitOfWorkFactory, loaded: LoadedDemoSpace) -> UserId:
    """El usuario de la cuenta padre, que es quien actúa en su espacio de demostración."""
    async with uow_factory() as uow:
        user_id = await uow.accounts.first_user_id(loaded.parent_tenant_id)
    if user_id is None:
        msg = "La cuenta no tiene usuario que envíe y emita los documentos de ejemplo."
        raise DemoBillingError(msg)
    return user_id


# ------------------------------------------------------------ facturación de ejemplo

# El bloque SistemaInformatico de los registros de la demo (ADR-012). No es el
# de la app (``SYSTEM_PRODUCER_TAX_ID`` y ``INSTALLATION_NUMBER`` en sus
# ajustes): aquí va uno de la demo, con el NIF sintético que da
# el generador (``SYSTEM_PRODUCER_TAX_ID``: estable, con control correcto y que
# no lleva ningún cliente del dataset; Borja, 08/12/2026), y sus registros nunca
# se envían (``NullBillingRecordSubmission``, P-07).
DEMO_SYSTEM = SystemInfo(
    producer_name="KodigoLab",
    producer_tax_id=TaxId(SYSTEM_PRODUCER_TAX_ID),
    system_name="Kapataz",
    system_id="KZ",
    version="demo",
    installation_number="demo",
    only_verifactu=True,
    multi_taxpayer=True,
    has_multiple_taxpayers=True,
)


def demo_history(
    trade: Trade, seed: int, clock: Clock, *, with_offers: bool = True
) -> tuple[HistoryDocument, ...]:
    """Los documentos del histórico de ejemplo, si los PDF de ``samples/`` son de ``seed``.

    Las medidas los piden sin las ofertas: las cifras de sus casos se calcularon sin ellas.
    """
    generated_with = manifest_seed()
    if seed != generated_with:
        msg = (
            f"los PDF de samples/ son de la semilla {generated_with}; con otra semilla, "
            "usa --without-history."
        )
        raise DemoDataError(msg)
    return load_history(
        trade.value,
        created_at=clock.now(),
        purchases_dir=PURCHASES_DIR if with_offers else None,
    )


# ------------------------------------------------------------ base de datos


@dataclass(frozen=True, slots=True)
class ConnectedRole:
    """Atributos del rol conectado que harían que RLS no filtrase."""

    superuser: bool
    bypass_rls: bool
    table_owner: bool

    def unsafe_reasons(self) -> list[str]:
        flags = (
            (self.superuser, "es superusuario"),
            (self.bypass_rls, "tiene BYPASSRLS"),
            (self.table_owner, "tiene los privilegios del propietario de las tablas"),
        )
        return [reason for flag, reason in flags if flag]


class UnsafeRoleError(Exception):
    """El rol conectado se saltaría RLS: la carga no garantizaría el aislamiento."""


# Como tests/integration/test_rls.py, y un poco más: el propietario se salta
# RLS (tenants no tiene FORCE), y también quien hereda sus privilegios. Con
# pg_has_role(…, 'USAGE') cuenta el propio propietario y cualquier miembro suyo
# con INHERIT.
_ROLE_QUERY = text(
    "SELECT r.rolsuper, r.rolbypassrls, EXISTS ("
    "SELECT 1 FROM pg_catalog.pg_tables t WHERE t.schemaname = 'public' "
    "AND pg_catalog.pg_has_role(current_user, t.tableowner, 'USAGE')) "
    "FROM pg_catalog.pg_roles r WHERE r.rolname = current_user"
)


class Database(Protocol):
    @property
    def uow_factory(self) -> PurchaseUnitOfWorkFactory: ...

    async def connected_role(self) -> ConnectedRole: ...

    async def dispose(self) -> None: ...


class SqlDatabase:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine
        self._uow_factory = SqlAlchemyUnitOfWorkFactory(engine)

    @property
    def uow_factory(self) -> PurchaseUnitOfWorkFactory:
        return self._uow_factory

    async def connected_role(self) -> ConnectedRole:
        async with self._engine.connect() as conn:
            superuser, bypass_rls, table_owner = (await conn.execute(_ROLE_QUERY)).one()
        return ConnectedRole(bool(superuser), bool(bypass_rls), bool(table_owner))

    async def dispose(self) -> None:
        await self._engine.dispose()


def open_storage(settings: Settings) -> FileStoragePort:
    """Donde la app guarda los PDF importados (``UPLOADS_DIR``). Las pruebas lo sustituyen."""
    return LocalFileStorage(settings.uploads_dir)


def open_index(settings: Settings, uow_factory: UnitOfWorkFactory) -> ReindexAccount:
    """El reindexado de una cuenta con el modelo en uso. Las pruebas lo sustituyen."""
    embeddings = build_embeddings(settings)
    return ReindexAccount(
        uow_factory,
        IndexHistoricalDocument(uow_factory, embeddings),
        IndexQuote(uow_factory, embeddings),
    )


def open_database(settings: Settings) -> Database:
    """Motor con ``DATABASE_URL`` y su unidad de trabajo.

    Las pruebas lo sustituyen para conectar con su base de datos desechable.
    """
    return SqlDatabase(create_engine(settings.database_url, pool_size=1, max_overflow=0))


async def check_role(database: Database) -> None:
    """Falla si el rol conectado se saltaría RLS (S3-07)."""
    reasons = (await database.connected_role()).unsafe_reasons()
    if reasons:
        msg = (
            f"el rol conectado {', '.join(reasons)}, así que RLS no lo filtraría. "
            "Usa en DATABASE_URL el rol de la app (kapataz_app)."
        )
        raise UnsafeRoleError(msg)


async def _run(
    settings: Settings, account: str | TenantId, trade: Trade, seed: int, *, with_history: bool
) -> tuple[LoadedDemoSpace, ReindexReport]:
    clock = SystemClock()
    # Antes de conectar: si falta el histórico, no se escribe nada.
    history = demo_history(trade, seed, clock) if with_history else ()
    database = open_database(settings)
    try:
        await check_role(database)
        loaded = await seed_demo(
            database.uow_factory,
            clock,
            account=account,
            trade=trade,
            seed=seed,
            history=history,
            storage=open_storage(settings) if history else None,
        )
        indexed = await open_index(settings, database.uow_factory).execute(loaded.demo_tenant_id)
        return loaded, indexed
    finally:
        await database.dispose()


# ------------------------------------------------------------------ la orden


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="seed_demo",
        description="Carga datos de ejemplo en el espacio de demostración de una cuenta.",
    )
    account = parser.add_mutually_exclusive_group(required=True)
    account.add_argument("--account", help="email del usuario de una cuenta existente")
    account.add_argument("--account-id", type=UUID, help="id de una cuenta existente")
    parser.add_argument(
        "--trade", required=True, choices=[trade.value for trade in Trade], help="profesional"
    )
    parser.add_argument(
        "--seed", type=int, default=DEFAULT_SEED, help="semilla (por defecto, la de samples/)"
    )
    parser.add_argument(
        "--without-history",
        action="store_true",
        help="sin el histórico de documentos importados (los PDF de samples/)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    configure_logging()
    trade = Trade(args.trade)
    account: str | TenantId = args.account if args.account_id is None else TenantId(args.account_id)
    started = time.perf_counter()
    try:
        loaded, indexed = asyncio.run(
            _run(Settings(), account, trade, args.seed, with_history=not args.without_history)
        )
    except _DATABASE_ERRORS as error:
        # Antes que ValueError: algún error de asyncpg también lo es. El texto
        # de PostgreSQL puede llevar valores en DETAIL: solo se apunta el tipo.
        _log.warning(
            "demo_space_failed", use_case="load_demo_space", error_type=type(error).__name__
        )
        sys.stderr.write(DATABASE_FAILED)
        return EXIT_ERROR
    except (
        DomainError,
        ValueError,
        UnsafeRoleError,
        DemoDataError,
        DemoBillingError,
    ) as error:
        # Ni los errores del dominio, ni los de configuración (hide_input_in_errors),
        # ni el del rol llevan en el mensaje el email u otros datos.
        sys.stderr.write(f"{FAILED}: {error}\n")
        return EXIT_ERROR
    duration_ms = round((time.perf_counter() - started) * 1000)
    billing = loaded.billing
    _log.info(
        "demo_space_loaded",
        use_case="load_demo_space",
        tenant_id=str(loaded.parent_tenant_id),
        demo_tenant_id=str(loaded.demo_tenant_id),
        trade=trade.value,
        seed=args.seed,
        customers=loaded.customers,
        catalog_items=loaded.catalog_items,
        quotes=loaded.quotes,
        historical_documents=loaded.historical_documents,
        purchases=loaded.purchases,
        documents_in_review=loaded.documents_in_review,
        discarded_documents=loaded.discarded_documents,
        indexed_documents=indexed.indexed,
        indexed_chunks=indexed.chunks,
        documents_without_vectors=indexed.without_vectors,
        issued_invoices=len(billing.invoices),
        payments=billing.payment_count,
        duration_ms=duration_ms,
    )
    sys.stdout.write(
        f"Espacio de demostración creado. demo_tenant_id={loaded.demo_tenant_id} "
        f"profesional=1 clientes={loaded.customers} catalogo={loaded.catalog_items} "
        f"presupuestos={loaded.quotes} historico={loaded.historical_documents} "
        f"compras={loaded.purchases} "
        f"en_revision={loaded.documents_in_review} descartados={loaded.discarded_documents} "
        f"indexados={indexed.indexed} fragmentos={indexed.chunks} "
        f"sin_vectores={indexed.without_vectors} emitidas={len(billing.invoices)} "
        f"cobros={billing.payment_count}\n"
    )
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
