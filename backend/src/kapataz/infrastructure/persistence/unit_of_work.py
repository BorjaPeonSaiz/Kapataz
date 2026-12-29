"""Unidad de trabajo con SQLAlchemy: una transacción por caso de uso (ADR-001, ADR-024).

Las reglas que guarda la base de datos con SQLSTATE propio y problema en la
API (``KZF02``, ``KZF08``, ``KZQ0x``, ``KZA01``) salen de aquí como errores de la aplicación
(``sql_errors``): ni los casos de uso ni la API conocen los SQLSTATE.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from kapataz.application.ports.ai_usage import AiUsageRepository
from kapataz.application.ports.audit import AuditEventRepository
from kapataz.application.ports.auth_throttle import AuthThrottleRepository
from kapataz.application.ports.billing_queries import BillingQueries
from kapataz.application.ports.conversation_retention import ConversationRetention
from kapataz.application.ports.documents import HistoricalRepository, SourceDocumentRepository
from kapataz.application.ports.email import AccountEmailQueue
from kapataz.application.ports.ingestion import IngestionQueue
from kapataz.application.ports.invoice_book import InvoiceBookReader
from kapataz.application.ports.pending_actions import PendingActionRepository
from kapataz.application.ports.persistence import AccountRepository
from kapataz.application.ports.platform import PlatformRepository
from kapataz.application.ports.purchase_queries import PurchaseQueries
from kapataz.application.ports.purchases import (
    PurchaseRepository,
    PurchaseUnitOfWork,
    SupplierRepository,
)
from kapataz.application.ports.receivables import Receivables
from kapataz.application.ports.repositories import (
    BillingChainRepository,
    CatalogRepository,
    CustomerRepository,
    InvoiceRepository,
    PaymentRepository,
    ProfessionalRepository,
    QuoteRepository,
    SeriesCounterRepository,
)
from kapataz.application.ports.search import IndexingQueue, SearchIndexRepository
from kapataz.application.ports.speech import TranscriptionQueue, TranscriptionRepository
from kapataz.domain.accounts.model import TenantId
from kapataz.infrastructure.persistence.account_repository import SqlAccountRepository
from kapataz.infrastructure.persistence.ai_usage_repository import SqlAiUsageRepository
from kapataz.infrastructure.persistence.audit_repository import SqlAuditEventRepository
from kapataz.infrastructure.persistence.auth_throttle_repository import (
    SqlAuthThrottleRepository,
)
from kapataz.infrastructure.persistence.billing_chain_repository import (
    SqlBillingChainRepository,
    SqlSeriesCounterRepository,
)
from kapataz.infrastructure.persistence.billing_queries import SqlBillingQueries
from kapataz.infrastructure.persistence.conversation_retention import SqlConversationRetention
from kapataz.infrastructure.persistence.document_repository import (
    SqlHistoricalRepository,
    SqlSourceDocumentRepository,
)
from kapataz.infrastructure.persistence.invoice_book import SqlInvoiceBook
from kapataz.infrastructure.persistence.invoice_repository import SqlInvoiceRepository
from kapataz.infrastructure.persistence.master_data_repositories import (
    SqlCatalogRepository,
    SqlCustomerRepository,
    SqlPaymentRepository,
    SqlProfessionalRepository,
)
from kapataz.infrastructure.persistence.pending_action_repository import (
    SqlPendingActionRepository,
)
from kapataz.infrastructure.persistence.platform_repository import SqlPlatformRepository
from kapataz.infrastructure.persistence.purchase_queries import SqlPurchaseQueries
from kapataz.infrastructure.persistence.purchase_repository import (
    SqlPurchaseRepository,
    SqlSupplierRepository,
)
from kapataz.infrastructure.persistence.quote_repository import SqlQuoteRepository
from kapataz.infrastructure.persistence.receivables import SqlReceivables
from kapataz.infrastructure.persistence.search_index_repository import SqlSearchIndexRepository
from kapataz.infrastructure.persistence.session_config import set_tenant
from kapataz.infrastructure.persistence.sql_errors import database_rule_error
from kapataz.infrastructure.persistence.tenant_scope import TenantScope
from kapataz.infrastructure.persistence.transcription_repository import (
    SqlTranscriptionRepository,
)
from kapataz.infrastructure.queue.sql_queue import (
    SqlAccountEmailQueue,
    SqlIndexingQueue,
    SqlIngestionQueue,
    SqlTranscriptionQueue,
)

_log = structlog.get_logger(__name__)


class SqlAlchemyUnitOfWork:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._scope = TenantScope()
        self._accounts = SqlAccountRepository(session)
        self._auth_throttles = SqlAuthThrottleRepository(session)
        self._account_emails = SqlAccountEmailQueue(session)
        self._platform = SqlPlatformRepository(session)
        self._professional = SqlProfessionalRepository(session, self._scope)
        self._customers = SqlCustomerRepository(session, self._scope)
        self._catalog = SqlCatalogRepository(session, self._scope)
        self._quotes = SqlQuoteRepository(session, self._scope)
        self._invoices = SqlInvoiceRepository(session, self._scope)
        self._payments = SqlPaymentRepository(session, self._scope)
        self._series_counters = SqlSeriesCounterRepository(session, self._scope)
        self._billing_chain = SqlBillingChainRepository(session, self._scope)
        self._documents = SqlSourceDocumentRepository(session, self._scope)
        self._historical = SqlHistoricalRepository(session, self._scope)
        self._suppliers = SqlSupplierRepository(session, self._scope)
        self._purchases = SqlPurchaseRepository(session, self._scope)
        self._purchase_queries = SqlPurchaseQueries(session, self._scope)
        self._ingestion_queue = SqlIngestionQueue(session, self._scope)
        self._search_index = SqlSearchIndexRepository(session, self._scope)
        self._indexing_queue = SqlIndexingQueue(session, self._scope)
        self._ai_usage = SqlAiUsageRepository(session, self._scope)
        self._billing_queries = SqlBillingQueries(session, self._scope)
        self._receivables = SqlReceivables(session, self._scope)
        self._invoice_book = SqlInvoiceBook(session, self._scope)
        self._conversation_retention = SqlConversationRetention(session, self._scope)
        self._pending_actions = SqlPendingActionRepository(session, self._scope)
        self._audit_events = SqlAuditEventRepository(session, self._scope)
        self._transcriptions = SqlTranscriptionRepository(session, self._scope)
        self._transcription_queue = SqlTranscriptionQueue(session, self._scope)

    @property
    def accounts(self) -> AccountRepository:
        return self._accounts

    @property
    def auth_throttles(self) -> AuthThrottleRepository:
        return self._auth_throttles

    @property
    def account_emails(self) -> AccountEmailQueue:
        return self._account_emails

    @property
    def platform(self) -> PlatformRepository:
        return self._platform

    @property
    def professional(self) -> ProfessionalRepository:
        return self._professional

    @property
    def customers(self) -> CustomerRepository:
        return self._customers

    @property
    def catalog(self) -> CatalogRepository:
        return self._catalog

    @property
    def quotes(self) -> QuoteRepository:
        return self._quotes

    @property
    def invoices(self) -> InvoiceRepository:
        return self._invoices

    @property
    def payments(self) -> PaymentRepository:
        return self._payments

    @property
    def series_counters(self) -> SeriesCounterRepository:
        return self._series_counters

    @property
    def billing_chain(self) -> BillingChainRepository:
        return self._billing_chain

    @property
    def documents(self) -> SourceDocumentRepository:
        return self._documents

    @property
    def historical(self) -> HistoricalRepository:
        return self._historical

    @property
    def suppliers(self) -> SupplierRepository:
        return self._suppliers

    @property
    def purchases(self) -> PurchaseRepository:
        return self._purchases

    @property
    def purchase_queries(self) -> PurchaseQueries:
        return self._purchase_queries

    @property
    def ingestion_queue(self) -> IngestionQueue:
        return self._ingestion_queue

    @property
    def search_index(self) -> SearchIndexRepository:
        return self._search_index

    @property
    def indexing_queue(self) -> IndexingQueue:
        return self._indexing_queue

    @property
    def ai_usage(self) -> AiUsageRepository:
        return self._ai_usage

    @property
    def billing_queries(self) -> BillingQueries:
        return self._billing_queries

    @property
    def receivables(self) -> Receivables:
        return self._receivables

    @property
    def invoice_book(self) -> InvoiceBookReader:
        return self._invoice_book

    @property
    def conversation_retention(self) -> ConversationRetention:
        return self._conversation_retention

    @property
    def pending_actions(self) -> PendingActionRepository:
        return self._pending_actions

    @property
    def audit_events(self) -> AuditEventRepository:
        return self._audit_events

    @property
    def transcriptions(self) -> TranscriptionRepository:
        return self._transcriptions

    @property
    def transcription_queue(self) -> TranscriptionQueue:
        return self._transcription_queue

    async def set_tenant(self, tenant_id: TenantId) -> None:
        await set_tenant(self._session, tenant_id)
        self._scope.set(tenant_id)

    async def commit(self) -> None:
        await self._session.commit()


class SqlAlchemyUnitOfWorkFactory:
    def __init__(self, engine: AsyncEngine) -> None:
        self._sessionmaker = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def __call__(self) -> AsyncIterator[PurchaseUnitOfWork]:
        # Al cerrar la sesión sin commit, SQLAlchemy hace rollback.
        async with self._sessionmaker() as session:
            try:
                yield SqlAlchemyUnitOfWork(session)
            except DBAPIError as error:
                # Al escribir o al confirmar (los triggers diferidos). Se registra
                # el SQLSTATE, nunca el texto de PostgreSQL (S2-03); la traza
                # encadenada la escribe sin él safe_traceback.
                rule = database_rule_error(error)
                if rule is None:
                    raise
                _log.warning("regla_de_base_de_datos", sqlstate=rule.sqlstate, slug=rule.slug)
                raise rule from error
