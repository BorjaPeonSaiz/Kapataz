"""Raíz de composición: decide qué adaptador va detrás de cada puerto (ADR-001).

Queda fuera del contrato de capas: es el único sitio que conoce a la vez la
configuración, los adaptadores concretos y los casos de uso.
"""

import secrets
from dataclasses import dataclass
from pathlib import Path

import structlog
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine

from kapataz.api.app import create_app
from kapataz.application.agent.action_executors import PendingActionExecutors
from kapataz.application.agent.circuit_breaker import GuardedBinder, LlmCircuitBreaker
from kapataz.application.agent.executors import ToolExecutor, ToolRegistry
from kapataz.application.agent.invoice_drafters import (
    CorrectionProposalDrafter,
    InvoiceProposalDrafter,
    PaymentProposalDrafter,
)
from kapataz.application.agent.llm_binding import LlmBinder, UnmeteredBinder
from kapataz.application.agent.orchestrator import AgentOrchestrator
from kapataz.application.agent.proposals import ProposalDesk
from kapataz.application.agent.purchase_tools import purchase_executors
from kapataz.application.agent.query_tools import query_executors
from kapataz.application.agent.quote_drafter import QuoteProposalDrafter
from kapataz.application.agent.similar_work import SimilarWorkExecutor
from kapataz.application.ai_usage.chat_admission import ChatAdmission, ChatAdmissionGate
from kapataz.application.ai_usage.metering import (
    AiUsageMeter,
    AiUsagePolicy,
    MeteredInterpreter,
)
from kapataz.application.ai_usage.monthly_usage import MonthlyUsageReader
from kapataz.application.auth_throttle import AuthThrottle
from kapataz.application.interpretation.account_dictionary import UnitOfWorkAccountDictionary
from kapataz.application.interpretation.interpreter import LlmDocumentInterpreter
from kapataz.application.paying_account import PayingAccountSubscriptions
from kapataz.application.ports.agent import AgentStore
from kapataz.application.ports.document_changes import DocumentChangeFeed
from kapataz.application.ports.email import EmailPort
from kapataz.application.ports.embeddings import EmbeddingPort
from kapataz.application.ports.file_storage import FileStoragePort
from kapataz.application.ports.fiscal import BillingRecordSubmissionPort
from kapataz.application.ports.ingestion import DocumentInterpreterPort
from kapataz.application.ports.llm import LlmPort
from kapataz.application.ports.pdf_render import PdfRenderPort
from kapataz.application.ports.persistence import DatabaseProbe, UnitOfWorkFactory
from kapataz.application.ports.platform import PlatformOperator
from kapataz.application.ports.pseudonymizer import PseudonymizerPort
from kapataz.application.ports.purchases import PurchaseUnitOfWorkFactory
from kapataz.application.ports.search import SearchPort
from kapataz.application.ports.security import PasswordHasher
from kapataz.application.ports.speech import AudioStore, TranscriptionPort
from kapataz.application.ports.structured_llm import AiSettingsPort, StructuredLlmPort
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.ports.suspicious_sources import SuspiciousSourcesPort
from kapataz.application.services import AppServices, PlatformServices
from kapataz.application.use_cases.accept_ai_notice import AcceptAiNotice
from kapataz.application.use_cases.account_links import AccountLinkBuilder
from kapataz.application.use_cases.account_space import GetSpaceStatus, SwitchAccountSpace
from kapataz.application.use_cases.admin.forget_former_data import ForgetFormerData
from kapataz.application.use_cases.admin.platform_admins import SetUpPlatformAdmin
from kapataz.application.use_cases.admin.reindex_account import ReindexAccount
from kapataz.application.use_cases.admin.verify_billing_chain import VerifyBillingChain
from kapataz.application.use_cases.authenticate_session import AuthenticateSession
from kapataz.application.use_cases.catalog.archive_catalog_item import ArchiveCatalogItem
from kapataz.application.use_cases.catalog.create_catalog_item import CreateCatalogItem
from kapataz.application.use_cases.catalog.list_catalog_items import ListCatalogItems
from kapataz.application.use_cases.catalog.restore_catalog_item import RestoreCatalogItem
from kapataz.application.use_cases.catalog.suggestions import (
    AcceptCatalogSuggestion,
    DismissCatalogSuggestion,
    ListCatalogSuggestions,
)
from kapataz.application.use_cases.catalog.update_catalog_item import UpdateCatalogItem
from kapataz.application.use_cases.change_password import ChangePassword
from kapataz.application.use_cases.check_health import CheckHealth
from kapataz.application.use_cases.complete_login import CompleteLogin
from kapataz.application.use_cases.conversations import (
    DeleteConversation,
    GetConversation,
    ListConversations,
)
from kapataz.application.use_cases.customers.create_customer import CreateCustomer
from kapataz.application.use_cases.customers.get_customer import GetCustomer
from kapataz.application.use_cases.customers.search_customers import SearchCustomers
from kapataz.application.use_cases.customers.update_customer import UpdateCustomer
from kapataz.application.use_cases.demo_space_billing import DemoBiller
from kapataz.application.use_cases.documents.approve_document import ApproveDocument
from kapataz.application.use_cases.documents.check_photo_notice import CheckPhotoNotice
from kapataz.application.use_cases.documents.correct_extraction import CorrectExtraction
from kapataz.application.use_cases.documents.delete_document import DeleteDocument
from kapataz.application.use_cases.documents.exclude_document import ExcludeDocument
from kapataz.application.use_cases.documents.get_document import GetDocument
from kapataz.application.use_cases.documents.get_document_file import GetDocumentFile
from kapataz.application.use_cases.documents.import_documents import ImportDocuments
from kapataz.application.use_cases.documents.import_photos import ImportPhotos
from kapataz.application.use_cases.documents.list_documents import ListDocuments
from kapataz.application.use_cases.documents.propose_customers import ProposeCustomers
from kapataz.application.use_cases.documents.propose_suppliers import ProposeSuppliers
from kapataz.application.use_cases.documents.reclassify_document import ReclassifyDocument
from kapataz.application.use_cases.documents.reopen_document import ReopenDocument
from kapataz.application.use_cases.documents.retry_document import RetryDocument
from kapataz.application.use_cases.documents.sweep_orphan_photos import SweepOrphanPhotos
from kapataz.application.use_cases.documents.watch_document_progress import (
    WatchDocumentProgress,
)
from kapataz.application.use_cases.empty_demo_space import EmptyDemoSpace
from kapataz.application.use_cases.import_document import ImportDocument
from kapataz.application.use_cases.ingest_document import IngestDocument
from kapataz.application.use_cases.invoices.corrections import (
    CorrectOverbilling,
    CreateCorrection,
    GetCorrectionOptions,
    UpdateCorrectiveDraft,
)
from kapataz.application.use_cases.invoices.create_invoice_drafts import (
    CreateInvoiceDraft,
    InvoiceQuote,
)
from kapataz.application.use_cases.invoices.delete_invoice_draft import DeleteInvoiceDraft
from kapataz.application.use_cases.invoices.export_book import ExportInvoiceBook, GetInvoiceBook
from kapataz.application.use_cases.invoices.get_claim import GetClaim
from kapataz.application.use_cases.invoices.get_invoice import GetInvoice
from kapataz.application.use_cases.invoices.invoice_history import GetInvoiceHistory
from kapataz.application.use_cases.invoices.invoice_pdf import RenderInvoicePdf
from kapataz.application.use_cases.invoices.issue_summary import GetIssueSummary
from kapataz.application.use_cases.invoices.list_invoices import (
    GetOverdueSummary,
    ListInvoicesPage,
)
from kapataz.application.use_cases.invoices.movements import RegisterMovement, VoidMovement
from kapataz.application.use_cases.invoices.quote_billing import CloseQuoteBilling, GetQuoteBilling
from kapataz.application.use_cases.invoices.update_invoice_draft import UpdateInvoiceDraft
from kapataz.application.use_cases.issue_invoice import IssueInvoice
from kapataz.application.use_cases.load_demo_space import LoadDemoSpace
from kapataz.application.use_cases.log_in import LogIn
from kapataz.application.use_cases.log_out import LogOut
from kapataz.application.use_cases.open_sessions import (
    CloseOtherSessions,
    CloseSession,
    ListOpenSessions,
)
from kapataz.application.use_cases.password_recovery import RequestPasswordReset, ResetPassword
from kapataz.application.use_cases.pending_actions.confirm_pending_action import (
    ConfirmPendingAction,
)
from kapataz.application.use_cases.pending_actions.create_quote_from_proposal import (
    CreateQuoteFromProposal,
)
from kapataz.application.use_cases.pending_actions.discard_pending_action import (
    DiscardPendingAction,
)
from kapataz.application.use_cases.pending_actions.get_pending_action import GetPendingAction
from kapataz.application.use_cases.pending_actions.invoice_proposals import (
    CreateCorrectionFromProposal,
    CreateInvoiceFromProposal,
    RegisterPaymentFromProposal,
)
from kapataz.application.use_cases.platform.access import (
    AuthenticatePlatformSession,
    ClosePlatformSession,
    ConfirmPlatformCode,
    OpenPlatformSession,
    SessionChanges,
)
from kapataz.application.use_cases.platform.administer import AdministerPlatform
from kapataz.application.use_cases.platform.administer_from_zone import AdministerFromZone
from kapataz.application.use_cases.platform.check_newest_opus import CheckNewestOpus
from kapataz.application.use_cases.platform.overview import ViewPlatform
from kapataz.application.use_cases.prices.propose_quote_lines import ProposeQuoteLines
from kapataz.application.use_cases.professional.get_professional import GetProfessional
from kapataz.application.use_cases.professional.save_professional import SaveProfessional
from kapataz.application.use_cases.purchases.list_purchases import ListPurchases
from kapataz.application.use_cases.purchases.manage_suppliers import (
    DeleteSupplier,
    GetSupplier,
    MergeSuppliers,
    UpdateSupplier,
)
from kapataz.application.use_cases.purchases.search_suppliers import SearchSuppliers
from kapataz.application.use_cases.purge_access_data import PurgeAccessData
from kapataz.application.use_cases.purge_account_files import PurgeAccountFiles
from kapataz.application.use_cases.purge_expired_conversations import PurgeExpiredConversations
from kapataz.application.use_cases.queries.usual_price import GetUsualPrice
from kapataz.application.use_cases.quotes.accept_quote import AcceptQuote
from kapataz.application.use_cases.quotes.create_quote_draft import CreateQuoteDraft
from kapataz.application.use_cases.quotes.discard_quote_version import DiscardQuoteVersion
from kapataz.application.use_cases.quotes.duplicate_quote import DuplicateQuote
from kapataz.application.use_cases.quotes.expire_quotes import ExpireQuotes
from kapataz.application.use_cases.quotes.get_quote import GetQuote
from kapataz.application.use_cases.quotes.get_quote_version import GetQuoteVersion
from kapataz.application.use_cases.quotes.list_quotes_page import ListQuotesPage
from kapataz.application.use_cases.quotes.quote_pdf import GetQuoteSendSummary, RenderQuotePdf
from kapataz.application.use_cases.quotes.reject_quote import RejectQuote
from kapataz.application.use_cases.quotes.revise_quote import ReviseQuote
from kapataz.application.use_cases.quotes.send_quote import SendQuote
from kapataz.application.use_cases.quotes.update_quote_draft import UpdateQuoteDraft
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.application.use_cases.register_account import RegisterAccount
from kapataz.application.use_cases.search.index_document import IndexHistoricalDocument
from kapataz.application.use_cases.search.index_invoice import IndexInvoice
from kapataz.application.use_cases.search.index_quote import IndexQuote
from kapataz.application.use_cases.second_factor import (
    ChangeSecondFactor,
    GetSecondFactorStatus,
    PrepareSecondFactor,
)
from kapataz.application.use_cases.second_factor_check import SecondFactorCheck
from kapataz.application.use_cases.send_account_email import SendAccountEmail
from kapataz.application.use_cases.set_up_demo_space import SetUpDemoSpace
from kapataz.application.use_cases.speech.cancel_transcription import CancelTranscription
from kapataz.application.use_cases.speech.get_transcription import GetTranscription
from kapataz.application.use_cases.speech.purge_transcriptions import (
    PurgeTranscriptions,
    SweepOrphanAudio,
)
from kapataz.application.use_cases.speech.run_transcription import RunTranscription
from kapataz.application.use_cases.speech.start_transcription import StartTranscription
from kapataz.application.use_cases.stream_chat_reply import StreamChatReply
from kapataz.application.use_cases.support_contact import SupportContact
from kapataz.application.use_cases.verify_email import VerifyEmail
from kapataz.domain.accounts.throttling import AuthLimits
from kapataz.domain.aeat_limits import MAX_SYSTEM_VERSION_LENGTH
from kapataz.domain.assistant.pending_action import PendingActionSigner
from kapataz.domain.assistant.tools import ToolName
from kapataz.domain.billing.billing_record import SystemInfo
from kapataz.domain.clock import Clock
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.speech.quota import VoiceDailyQuota
from kapataz.infrastructure.clock import SystemClock
from kapataz.infrastructure.demo.packaged import PackagedDemoDataset
from kapataz.infrastructure.email.fake_email import FakeEmail
from kapataz.infrastructure.email.smtp_email import SmtpEmail
from kapataz.infrastructure.embeddings.local_embeddings import LocalEmbeddings
from kapataz.infrastructure.export.invoice_book_files import InvoiceBookFiles
from kapataz.infrastructure.fiscal.null_submission import NullBillingRecordSubmission
from kapataz.infrastructure.llm.claude_chat import ClaudeLlm
from kapataz.infrastructure.llm.claude_structured import ClaudeStructuredLlm
from kapataz.infrastructure.llm.fake_llm import FakeLlm
from kapataz.infrastructure.llm.model_catalog import ClaudeModelCatalog
from kapataz.infrastructure.llm.pending_interpreter import PendingInterpreter
from kapataz.infrastructure.logging.setup import configure_logging
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from kapataz.infrastructure.pdf.pdfplumber_reader import PdfPlumberReader
from kapataz.infrastructure.pdf.photo_converter import PillowPhotoConverter
from kapataz.infrastructure.pdf.qr_matrix import ReportLabQrEncoder
from kapataz.infrastructure.pdf.reportlab_renderer import ReportLabRenderer
from kapataz.infrastructure.pdf.tesseract_ocr import TesseractOcr
from kapataz.infrastructure.persistence.agent_store import PostgresAgentStore
from kapataz.infrastructure.persistence.database import SqlDatabaseProbe, create_engine
from kapataz.infrastructure.persistence.document_changes import PostgresDocumentChangeFeed
from kapataz.infrastructure.persistence.platform_changes import SqlPlatformOperator
from kapataz.infrastructure.persistence.platform_settings import SqlAiSettings
from kapataz.infrastructure.persistence.suspicious_sources import SqlSuspiciousSources
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer
from kapataz.infrastructure.privacy.presidio_pseudonymizer import (
    CHAT_PSEUDONYMIZATION_TIMEOUT_SECONDS,
    PresidioPseudonymizer,
)
from kapataz.infrastructure.queue.worker_app import (
    HEARTBEAT_FILE,
    VOICE_HEARTBEAT_FILE,
    build_procrastinate_app,
    build_voice_procrastinate_app,
    procrastinate_conninfo,
    run_voice_worker,
    run_worker,
)
from kapataz.infrastructure.search.hybrid_postgres_search import HybridPostgresSearch
from kapataz.infrastructure.security.argon2_hasher import Argon2PasswordHasher
from kapataz.infrastructure.security.pending_action_signer import (
    MIN_SECRET_BYTES,
    HmacPendingActionSigner,
)
from kapataz.infrastructure.security.second_factor_codes import TotpSecondFactorCodes
from kapataz.infrastructure.security.throttle_keys import HmacThrottleKeys
from kapataz.infrastructure.settings import OperatorSettings, Settings, VoiceWorkerSettings
from kapataz.infrastructure.speech.audio_store import TmpfsAudioStore
from kapataz.infrastructure.speech.fake_transcription import FakeTranscription
from kapataz.infrastructure.speech.vocabulary import load_trade_vocabulary
from kapataz.infrastructure.speech.whisper_transcription import FasterWhisper
from kapataz.infrastructure.storage.local_file_storage import LocalFileStorage

# Pausa entre trozos del FakeLlm fuera de las pruebas, para que el streaming se vea.
FAKE_LLM_CHUNK_DELAY_SECONDS = 0.04

_log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Container:
    settings: Settings
    services: AppServices
    engine: AsyncEngine
    document_changes: PostgresDocumentChangeFeed | None = None
    # Búsqueda de trabajos parecidos (ADR-007), la de ``buscar_trabajos_similares``;
    # el modelo de la consulta se carga en la primera búsqueda.
    search: SearchPort | None = None

    async def aclose(self) -> None:
        if self.document_changes is not None:
            await self.document_changes.aclose()
        await self.engine.dispose()


def build_services(
    settings: Settings,
    *,
    uow_factory: PurchaseUnitOfWorkFactory,
    database_probe: DatabaseProbe,
    clock: Clock,
    llm: LlmPort,
    subscriptions: SubscriptionPort,
    billing_submission: BillingRecordSubmissionPort,
    hasher: PasswordHasher,
    storage: FileStoragePort,
    document_changes: DocumentChangeFeed,
    agent_store: AgentStore,
    llm_binder: LlmBinder,
    suspicious_sources: SuspiciousSourcesPort,
    search: SearchPort | None = None,
    pseudonymizer: PseudonymizerPort | None = None,
    action_executors: PendingActionExecutors | None = None,
    chat_admission: ChatAdmission | None = None,
    pdf_render: PdfRenderPort | None = None,
    audio_store: AudioStore | None = None,
    auth_limits: AuthLimits | None = None,
) -> AppServices:
    # En la demostración, la suscripción es la de la cuenta que paga (RN-12).
    subscriptions = PayingAccountSubscriptions(subscriptions, uow_factory)
    # Una sola instancia: lo que firma el agente es lo que se comprueba al confirmar,
    # también con el secreto efímero de local.
    signer = build_pending_action_signer(settings)
    orchestrator = build_agent(
        llm=llm,
        llm_binder=llm_binder,
        pseudonymizer=pseudonymizer or build_chat_pseudonymizer(settings),
        uow_factory=uow_factory,
        agent_store=agent_store,
        suspicious_sources=suspicious_sources,
        search=search,
        signer=signer,
        clock=clock,
    )
    # Uno solo: su tope de PDF a la vez vale para presupuestos y facturas.
    renderer = pdf_render or ReportLabRenderer()
    invoice_book = GetInvoiceBook(uow_factory, clock)
    # El mismo tmpfs para subir y para borrar al cancelar (S9-02).
    voice_audio = audio_store or build_audio_store(settings)
    monthly_usage = MonthlyUsageReader(uow_factory, clock, AiUsagePolicy())
    # Uno solo para entrar, verificar, registrarse y recuperar: cuentan juntos.
    throttle = AuthThrottle(
        uow_factory, HmacThrottleKeys(settings.secret_key.get_secret_value()), clock, auth_limits
    )
    codes = build_second_factor_codes(settings)
    check = SecondFactorCheck(uow_factory, hasher, throttle, codes, clock)
    empty_demo_space = EmptyDemoSpace(uow_factory, PurgeAccountFiles(uow_factory, storage))
    return AppServices(
        clock=clock,
        platform=PlatformServices(
            open_session=OpenPlatformSession(uow_factory, hasher, throttle, codes, clock),
            authenticate_session=AuthenticatePlatformSession(uow_factory, clock),
            close_session=ClosePlatformSession(uow_factory),
            administer=AdministerFromZone(
                AdministerPlatform(SessionChanges(uow_factory), hasher),
                ConfirmPlatformCode(uow_factory, throttle, codes, clock),
            ),
            view=ViewPlatform(uow_factory, clock),
        ),
        register_account=RegisterAccount(uow_factory, hasher, throttle, clock),
        support_contact=SupportContact(uow_factory),
        verify_email=VerifyEmail(uow_factory, hasher, throttle, clock),
        request_password_reset=RequestPasswordReset(uow_factory, throttle, clock),
        reset_password=ResetPassword(uow_factory, hasher, throttle, clock),
        change_password=ChangePassword(uow_factory, hasher, throttle, clock),
        log_in=LogIn(uow_factory, hasher, throttle, clock),
        complete_login=CompleteLogin(uow_factory, check, throttle, clock),
        list_open_sessions=ListOpenSessions(uow_factory, clock),
        close_session=CloseSession(uow_factory, clock),
        close_other_sessions=CloseOtherSessions(uow_factory, clock),
        get_second_factor_status=GetSecondFactorStatus(uow_factory),
        prepare_second_factor=PrepareSecondFactor(uow_factory, codes, ReportLabQrEncoder()),
        change_second_factor=ChangeSecondFactor(uow_factory, check, throttle, clock),
        log_out=LogOut(uow_factory, clock),
        authenticate_session=AuthenticateSession(uow_factory, clock),
        switch_account_space=SwitchAccountSpace(uow_factory),
        get_space_status=GetSpaceStatus(
            uow_factory, real_invoicing=settings.real_invoicing_enabled
        ),
        set_up_demo_space=SetUpDemoSpace(
            uow_factory,
            clock,
            subscriptions,
            PackagedDemoDataset(settings.demo_files_dir),
            LoadDemoSpace(uow_factory, clock, storage=storage),
            DemoBiller(
                uow_factory=uow_factory,
                subscriptions=subscriptions,
                # Nunca el envío de verdad: son facturas inventadas (P-07, S10-44).
                submission=NullBillingRecordSubmission(),
                system=build_system_info(settings),
            ),
            empty_demo_space,
        ),
        empty_demo_space=empty_demo_space,
        accept_ai_notice=AcceptAiNotice(uow_factory, clock),
        monthly_usage=monthly_usage,
        stream_chat_reply=StreamChatReply(
            orchestrator, subscriptions, monthly_usage, admission=chat_admission
        ),
        list_conversations=ListConversations(agent_store, clock),
        get_conversation=GetConversation(agent_store, uow_factory, clock),
        delete_conversation=DeleteConversation(agent_store),
        check_health=CheckHealth(database_probe, llm, settings.git_commit),
        import_documents=ImportDocuments(
            ImportDocument(uow_factory, storage, clock), subscriptions
        ),
        import_photos=ImportPhotos(ImportDocument(uow_factory, storage, clock), subscriptions),
        check_photo_notice=CheckPhotoNotice(uow_factory),
        list_documents=ListDocuments(uow_factory),
        get_document=GetDocument(uow_factory),
        get_document_file=GetDocumentFile(uow_factory, storage),
        correct_extraction=CorrectExtraction(uow_factory, clock, subscriptions),
        approve_document=ApproveDocument(uow_factory, clock, subscriptions),
        exclude_document=ExcludeDocument(uow_factory, subscriptions),
        delete_document=DeleteDocument(uow_factory, storage, subscriptions),
        reopen_document=ReopenDocument(uow_factory, subscriptions),
        retry_document=RetryDocument(uow_factory, subscriptions),
        reclassify_document=ReclassifyDocument(uow_factory, subscriptions),
        propose_customers=ProposeCustomers(uow_factory),
        propose_suppliers=ProposeSuppliers(uow_factory),
        watch_document_progress=WatchDocumentProgress(uow_factory, document_changes),
        confirm_pending_action=ConfirmPendingAction(
            uow_factory,
            clock,
            signer,
            action_executors or build_action_executors(clock),
            subscriptions,
        ),
        discard_pending_action=DiscardPendingAction(uow_factory, clock),
        get_pending_action=GetPendingAction(uow_factory),
        list_quotes=ListQuotesPage(uow_factory),
        get_quote=GetQuote(uow_factory),
        get_quote_version=GetQuoteVersion(uow_factory),
        render_quote_pdf=RenderQuotePdf(uow_factory, clock, renderer),
        get_quote_send_summary=GetQuoteSendSummary(uow_factory, clock),
        create_quote_draft=CreateQuoteDraft(uow_factory, clock, subscriptions),
        update_quote_draft=UpdateQuoteDraft(uow_factory, clock, subscriptions),
        revise_quote=ReviseQuote(uow_factory, clock, subscriptions),
        send_quote=SendQuote(uow_factory, clock, subscriptions),
        accept_quote=AcceptQuote(uow_factory, clock, subscriptions),
        reject_quote=RejectQuote(uow_factory, clock, subscriptions),
        discard_quote_version=DiscardQuoteVersion(uow_factory, subscriptions),
        duplicate_quote=DuplicateQuote(uow_factory, clock, subscriptions),
        get_usual_price=GetUsualPrice(uow_factory, clock),
        propose_quote_lines=ProposeQuoteLines(uow_factory, clock),
        list_catalog_items=ListCatalogItems(uow_factory),
        create_catalog_item=CreateCatalogItem(uow_factory, clock, subscriptions),
        update_catalog_item=UpdateCatalogItem(uow_factory, subscriptions),
        archive_catalog_item=ArchiveCatalogItem(uow_factory, clock, subscriptions),
        restore_catalog_item=RestoreCatalogItem(uow_factory, subscriptions),
        list_catalog_suggestions=ListCatalogSuggestions(uow_factory, clock),
        accept_catalog_suggestion=AcceptCatalogSuggestion(uow_factory, clock, subscriptions),
        dismiss_catalog_suggestion=DismissCatalogSuggestion(uow_factory, clock, subscriptions),
        search_customers=SearchCustomers(uow_factory),
        list_purchases=ListPurchases(uow_factory),
        search_suppliers=SearchSuppliers(uow_factory),
        get_supplier=GetSupplier(uow_factory),
        update_supplier=UpdateSupplier(uow_factory, subscriptions),
        merge_suppliers=MergeSuppliers(uow_factory, subscriptions),
        delete_supplier=DeleteSupplier(uow_factory, subscriptions),
        create_customer=CreateCustomer(uow_factory, clock, subscriptions),
        get_customer=GetCustomer(uow_factory),
        update_customer=UpdateCustomer(uow_factory, subscriptions),
        get_professional=GetProfessional(uow_factory, clock),
        save_professional=SaveProfessional(uow_factory, clock, subscriptions),
        create_invoice_draft=CreateInvoiceDraft(uow_factory, clock, subscriptions),
        invoice_quote=InvoiceQuote(uow_factory, clock, subscriptions),
        get_quote_billing=GetQuoteBilling(uow_factory),
        close_quote_billing=CloseQuoteBilling(uow_factory, clock, subscriptions),
        get_invoice=GetInvoice(uow_factory, clock),
        update_invoice_draft=UpdateInvoiceDraft(uow_factory, clock, subscriptions),
        delete_invoice_draft=DeleteInvoiceDraft(uow_factory, clock, subscriptions),
        get_issue_summary=GetIssueSummary(uow_factory, clock),
        list_invoices=ListInvoicesPage(uow_factory, clock),
        render_invoice_pdf=RenderInvoicePdf(uow_factory, clock, renderer),
        get_invoice_book=invoice_book,
        export_invoice_book=ExportInvoiceBook(invoice_book, InvoiceBookFiles()),
        get_overdue_summary=GetOverdueSummary(uow_factory, clock),
        register_movement=RegisterMovement(uow_factory, clock, subscriptions),
        void_movement=VoidMovement(uow_factory, clock, subscriptions),
        get_claim=GetClaim(uow_factory, clock),
        get_invoice_history=GetInvoiceHistory(uow_factory),
        get_correction_options=GetCorrectionOptions(uow_factory),
        create_correction=CreateCorrection(uow_factory, clock, subscriptions),
        correct_overbilling=CorrectOverbilling(uow_factory, clock, subscriptions),
        update_corrective_draft=UpdateCorrectiveDraft(uow_factory, clock, subscriptions),
        issue_invoice=IssueInvoice(
            uow_factory,
            clock,
            subscriptions,
            billing_submission,
            build_system_info(settings),
            real_invoicing=settings.real_invoicing_enabled,
        ),
        start_transcription=StartTranscription(
            uow_factory,
            clock,
            voice_audio,
            subscriptions,
            VoiceDailyQuota(settings.voice_daily_audio_seconds),
            admission=chat_admission,
        ),
        get_transcription=GetTranscription(uow_factory, clock),
        cancel_transcription=CancelTranscription(uow_factory, clock, voice_audio),
    )


def build_action_executors(clock: Clock) -> PendingActionExecutors:
    """Lo que hace cada propuesta confirmada (ADR-018). Ninguna emite una factura (D5)."""
    return PendingActionExecutors(
        {
            ToolName.PROPOSE_QUOTE: CreateQuoteFromProposal(clock),
            ToolName.PROPOSE_INVOICE: CreateInvoiceFromProposal(clock),
            ToolName.PROPOSE_PAYMENT: RegisterPaymentFromProposal(clock),
            ToolName.PROPOSE_CORRECTIVE_INVOICE: CreateCorrectionFromProposal(clock),
        }
    )


def build_agent(
    *,
    llm: LlmPort,
    llm_binder: LlmBinder,
    pseudonymizer: PseudonymizerPort,
    uow_factory: PurchaseUnitOfWorkFactory,
    agent_store: AgentStore,
    suspicious_sources: SuspiciousSourcesPort,
    search: SearchPort | None,
    signer: PendingActionSigner,
    clock: Clock,
) -> AgentOrchestrator:
    """El bucle del agente del chat con sus consultas y sus propuestas (ADR-006, ADR-018, §4.6).

    Sin ``search`` (sin base de datos de búsqueda), ``buscar_trabajos_similares``
    no tiene ejecutor y el modelo recibe «no disponible». ``suspicious_sources``
    marca los resultados de las consultas que citan un documento sospechoso
    (S6-06).
    """
    executors: dict[ToolName, ToolExecutor] = dict(
        query_executors(uow_factory, clock, suspicious_sources)
    )
    executors.update(purchase_executors(uow_factory, suspicious_sources))
    if search is not None:
        executors[ToolName.SEARCH_SIMILAR_WORK] = SimilarWorkExecutor(search, agent_store)
    return AgentOrchestrator(
        llm=llm,
        binder=llm_binder,
        pseudonymizer=pseudonymizer,
        dictionaries=UnitOfWorkAccountDictionary(uow_factory),
        conversations=agent_store,
        traces=agent_store,
        registry=ToolRegistry(executors),
        proposals=ProposalDesk(
            {
                ToolName.PROPOSE_QUOTE: QuoteProposalDrafter(),
                ToolName.PROPOSE_INVOICE: InvoiceProposalDrafter(),
                ToolName.PROPOSE_PAYMENT: PaymentProposalDrafter(),
                ToolName.PROPOSE_CORRECTIVE_INVOICE: CorrectionProposalDrafter(),
            },
            uow_factory,
            signer,
            clock,
        ),
        clock=clock,
    )


@dataclass(frozen=True, slots=True)
class ChatMetering:
    """El modelo del chat contado y vigilado, y la admisión de cada turno con lo mismo."""

    binder: LlmBinder
    admission: ChatAdmission


def build_chat_metering(
    settings: Settings, uow_factory: UnitOfWorkFactory, ai_settings: AiSettingsPort, clock: Clock
) -> ChatMetering:
    """Con Claude, cada petición del chat se cuenta en la cuenta y en su turno (ADR-028).

    El límite se comprueba antes de enviar nada. Con ``FakeLlm`` no sale nada
    del servidor y no se cuenta. Por fuera de la contabilidad va el interruptor
    (RNF-08): tras 5 fallos seguidos, 60 s sin llamar al modelo y sin reservar.
    La admisión del turno (S6-04) mira el mismo interruptor y el mismo
    contador antes de guardar ni seudonimizar nada.
    """
    breaker = LlmCircuitBreaker(clock)
    match settings.llm_backend:
        case "fake":
            return ChatMetering(
                GuardedBinder(UnmeteredBinder(), breaker), ChatAdmissionGate(breaker=breaker)
            )
        case "claude":
            meter = AiUsageMeter(uow_factory, clock, AiUsagePolicy(), ai_settings)
            return ChatMetering(
                GuardedBinder(meter, breaker), ChatAdmissionGate(breaker=breaker, meter=meter)
            )


def build_llm(settings: Settings, ai_settings: AiSettingsPort) -> LlmPort:
    """El motor del chat. Con ``claude``, el modelo y el ``effort`` salen de ``platform_settings``.

    El uso lo cuenta ``build_chat_metering`` en cada turno.
    """
    match settings.llm_backend:
        case "fake":
            return FakeLlm(delay_seconds=FAKE_LLM_CHUNK_DELAY_SECONDS)
        case "claude":
            if settings.anthropic_api_key is None:
                msg = "LLM_BACKEND=claude necesita ANTHROPIC_API_KEY."
                raise ValueError(msg)
            return ClaudeLlm(settings.anthropic_api_key, ai_settings)


def build_chat_pseudonymizer(settings: Settings) -> PseudonymizerPort:
    """Con Claude, las tres capas de ADR-030 (spaCy se carga en el primer mensaje).

    Con ``FakeLlm`` nada sale del servidor: basta el seudonimizador determinista
    (diccionario y patrones), que no carga spaCy en la api.
    """
    match settings.llm_backend:
        case "fake":
            return FakePseudonymizer()
        case "claude":
            return PresidioPseudonymizer(timeout=CHAT_PSEUDONYMIZATION_TIMEOUT_SECONDS)


def build_pending_action_signer(settings: Settings) -> PendingActionSigner:
    """Firma de las propuestas del agente con su secreto propio (ADR-018).

    En producción el secreto es obligatorio (``Settings``). En local, sin él,
    se genera uno aleatorio para este proceso: las propuestas pendientes dejan
    de valer al reiniciar, que en desarrollo es lo esperable. Nunca se deriva
    de ``SECRET_KEY``.
    """
    if settings.pending_action_secret is None:
        _log.warning("secreto_de_propuestas_efimero")
        return HmacPendingActionSigner(secrets.token_bytes(MIN_SECRET_BYTES))
    return HmacPendingActionSigner(settings.pending_action_secret.get_secret_value().encode())


def build_second_factor_codes(settings: Settings) -> TotpSecondFactorCodes:
    """El segundo factor, con su clave propia (K5, ADR-025).

    En producción es obligatoria aquí y no en ``Settings``: el worker y las
    herramientas no la usan ni la reciben (S10-36). En local, sin ella, sale
    de ``SECRET_KEY`` con otra etiqueta: una aleatoria dejaría fuera, al
    reiniciar, a quien lo tuviera activado.
    """
    if settings.second_factor_key is None:
        if settings.is_production:
            msg = "En producción SECOND_FACTOR_KEY es obligatoria en la api (ADR-025)."
            raise ValueError(msg)
        _log.warning("clave_del_segundo_factor_local")
        return TotpSecondFactorCodes(f"local:{settings.secret_key.get_secret_value()}")
    return TotpSecondFactorCodes(settings.second_factor_key.get_secret_value())


def build_email(settings: Settings) -> EmailPort:
    match settings.email_backend:
        case "fake":
            return FakeEmail()
        case "smtp":
            if settings.smtp_host is None or settings.smtp_from is None:
                msg = "EMAIL_BACKEND=smtp necesita SMTP_HOST y SMTP_FROM."
                raise ValueError(msg)
            return SmtpEmail(
                host=settings.smtp_host,
                port=settings.smtp_port,
                sender=settings.smtp_from,
                user=settings.smtp_user,
                password=(
                    settings.smtp_password.get_secret_value() if settings.smtp_password else None
                ),
            )


def build_send_account_email(
    settings: Settings, uow_factory: UnitOfWorkFactory
) -> SendAccountEmail:
    """El envío de los emails de la cuenta, que solo hace el worker (F-03)."""
    return SendAccountEmail(
        uow_factory,
        build_email(settings),
        SystemClock(),
        AccountLinkBuilder(settings.public_base_url),
    )


def build_billing_submission(settings: Settings) -> BillingRecordSubmissionPort:
    """Envío de los registros de facturación. Hasta el Bloque 12 no envía nada (ADR-012).

    Con la emisión real abierta y sin envío a la AEAT, la app no arranca: así
    no se puede abrir por error.
    """
    if settings.real_invoicing_enabled:
        msg = (
            "REAL_INVOICING_ENABLED=true necesita el envío a la AEAT, que llega en el "
            "Bloque 12 (ADR-012)."
        )
        raise ValueError(msg)
    return NullBillingRecordSubmission()


# NIF ficticio del productor, el mismo que el de los datos de ejemplo
# (``SYSTEM_PRODUCER_TAX_ID`` de ``tools/synthetic``). Sus registros no se envían.
FICTITIOUS_PRODUCER_TAX_ID = "B39361134"
# Nombre e identificador de la app en los registros de facturación (ADR-012).
SYSTEM_NAME = "Kapataz"
SYSTEM_ID = "KZ"


def build_system_info(settings: Settings) -> SystemInfo:
    """El bloque SistemaInformatico de cada registro: quién produce la app y qué versión es.

    La versión es el commit hasta la 1.0.0 (ADR-032). Una factura real no sale
    con un productor ficticio: sin su NIF, la app no arranca.
    """
    tax_id = settings.system_producer_tax_id
    if tax_id is None:
        if settings.real_invoicing_enabled:
            msg = "REAL_INVOICING_ENABLED=true necesita SYSTEM_PRODUCER_TAX_ID (ADR-012)."
            raise ValueError(msg)
        tax_id = TaxId(FICTITIOUS_PRODUCER_TAX_ID)
    return SystemInfo(
        producer_name=settings.system_producer_name,
        producer_tax_id=tax_id,
        system_name=SYSTEM_NAME,
        system_id=SYSTEM_ID,
        version=settings.git_commit[:MAX_SYSTEM_VERSION_LENGTH],
        installation_number=settings.installation_number,
        only_verifactu=True,
        multi_taxpayer=True,
        has_multiple_taxpayers=True,
    )


def build_embeddings(settings: Settings) -> EmbeddingPort | None:
    """El modelo de embeddings en uso (ADR-007), sin cargarlo: se carga en el primer cálculo.

    Sin ``EMBEDDINGS_MODEL``, ninguno: la búsqueda va solo por texto y el
    indexado guarda solo el texto.
    """
    if settings.embeddings_model is None:
        return None
    return LocalEmbeddings.from_pinned(settings.embeddings_model, settings.embeddings_model_dir)


def build_container(settings: Settings) -> Container:
    # Antes que nada: con la emisión real abierta sin envío, no hay app.
    billing_submission = build_billing_submission(settings)
    engine = create_engine(settings.database_url)
    document_changes = PostgresDocumentChangeFeed(engine)
    uow_factory = SqlAlchemyUnitOfWorkFactory(engine)
    clock = SystemClock()
    ai_settings = SqlAiSettings(engine)
    search = HybridPostgresSearch(engine, build_embeddings(settings))
    chat_metering = build_chat_metering(settings, uow_factory, ai_settings, clock)
    services = build_services(
        settings,
        uow_factory=uow_factory,
        database_probe=SqlDatabaseProbe(engine),
        clock=clock,
        llm=build_llm(settings, ai_settings),
        # Hasta el Bloque 10 (Stripe) toda cuenta tiene la suscripción activa.
        subscriptions=FakeSubscriptions(),
        billing_submission=billing_submission,
        hasher=Argon2PasswordHasher(),
        storage=build_file_storage(settings),
        document_changes=document_changes,
        agent_store=PostgresAgentStore(engine),
        suspicious_sources=SqlSuspiciousSources(engine),
        llm_binder=chat_metering.binder,
        search=search,
        chat_admission=chat_metering.admission,
    )
    return Container(
        settings=settings,
        services=services,
        engine=engine,
        document_changes=document_changes,
        search=search,
    )


@dataclass(frozen=True, slots=True)
class AdminContainer:
    """Lo que hace ``kapataz-admin`` con el rol de la app, en ``kapataz-tools`` (S3-09)."""

    reindex_account: ReindexAccount
    verify_billing_chain: VerifyBillingChain
    view_platform: ViewPlatform
    forget_former_data: ForgetFormerData
    engine: AsyncEngine

    async def aclose(self) -> None:
        await self.engine.dispose()


def build_admin_container(settings: Settings) -> AdminContainer:
    engine = create_engine(settings.database_url)
    uow_factory = SqlAlchemyUnitOfWorkFactory(engine)
    embeddings = build_embeddings(settings)
    return AdminContainer(
        reindex_account=ReindexAccount(
            uow_factory,
            IndexHistoricalDocument(uow_factory, embeddings),
            IndexQuote(uow_factory, embeddings),
            IndexInvoice(uow_factory, embeddings),
        ),
        verify_billing_chain=VerifyBillingChain(uow_factory, SystemClock()),
        view_platform=ViewPlatform(uow_factory, SystemClock()),
        forget_former_data=ForgetFormerData(uow_factory),
        engine=engine,
    )


@dataclass(frozen=True, slots=True)
class OperatorContainer:
    """Lo que hace ``kapataz-admin`` como «servidor», en ``kapataz-operator`` (K28, ADR-031).

    Con el rol ``kapataz_operator``, que solo puede ejecutar sus funciones.
    """

    administer: AdministerPlatform
    operator: PlatformOperator
    set_up_admin: SetUpPlatformAdmin
    engine: AsyncEngine

    async def aclose(self) -> None:
        await self.engine.dispose()


def build_operator_container(settings: OperatorSettings) -> OperatorContainer:
    engine = create_engine(settings.database_url)
    operator = SqlPlatformOperator(engine)
    hasher = Argon2PasswordHasher()
    codes = TotpSecondFactorCodes(settings.second_factor_key.get_secret_value())
    return OperatorContainer(
        administer=AdministerPlatform(operator, hasher),
        operator=operator,
        set_up_admin=SetUpPlatformAdmin(operator, hasher, codes, SystemClock()),
        engine=engine,
    )


def build_app(settings: Settings | None = None) -> FastAPI:
    configure_logging()
    resolved = settings if settings is not None else Settings()
    container = build_container(resolved)
    return create_app(resolved, container.services, on_shutdown=container.aclose)


# ---------------------------------------------------------------- worker (ADR-026)


def build_audio_store(settings: VoiceWorkerSettings) -> AudioStore:
    """El audio dictado mientras espera: en el tmpfs que comparten la api y kapataz-voz (D3)."""
    return TmpfsAudioStore(settings.voice_audio_dir)


def build_file_storage(settings: Settings) -> LocalFileStorage:
    return LocalFileStorage(settings.uploads_dir)


def build_interpreter(
    settings: Settings, engine: AsyncEngine, uow_factory: PurchaseUnitOfWorkFactory
) -> DocumentInterpreterPort:
    """Clasificación y extracción con Claude (RF-IN-02 a RF-IN-05).

    Sin clave de la API (en local y en CI) no se llama a ninguna IA: el
    documento se queda leído (``PendingInterpreter``). Con clave, el modelo y
    el ``effort`` de cada ruta se leen de ``platform_settings`` en cada
    petición; si el superadministrador no los ha fijado, la ingesta espera
    con «la IA no está disponible» y no se envía nada.
    """
    if settings.anthropic_api_key is None:
        return PendingInterpreter()
    clock = SystemClock()
    pseudonymizer = PresidioPseudonymizer()
    dictionaries = UnitOfWorkAccountDictionary(uow_factory)

    def interpreter_with(llm: StructuredLlmPort) -> DocumentInterpreterPort:
        return LlmDocumentInterpreter(pseudonymizer, llm, dictionaries, clock)

    # Cada petición a Claude se cuenta en la cuenta del documento y respeta su
    # límite mensual, comprobado antes de enviarla (ADR-028). Si la ruta no
    # tiene modelo, no se reserva nada.
    ai_settings = SqlAiSettings(engine)
    meter = AiUsageMeter(uow_factory, clock, AiUsagePolicy(), ai_settings)
    return MeteredInterpreter(
        ClaudeStructuredLlm(settings.anthropic_api_key, ai_settings),
        meter,
        interpreter_with,
    )


def build_ingest_document(
    settings: Settings, engine: AsyncEngine, storage: FileStoragePort
) -> IngestDocument:
    uow_factory = SqlAlchemyUnitOfWorkFactory(engine)
    return IngestDocument(
        uow_factory,
        storage,
        ReadDocumentText(PdfPlumberReader(), TesseractOcr()),
        build_interpreter(settings, engine, uow_factory),
        photos=PillowPhotoConverter(),
    )


def build_check_newest_opus(
    settings: Settings, uow_factory: UnitOfWorkFactory
) -> CheckNewestOpus | None:
    """El aviso de un Opus nuevo (ADR-005). Sin clave de la API no se pregunta nada."""
    if settings.anthropic_api_key is None:
        return None
    return CheckNewestOpus(uow_factory, ClaudeModelCatalog(settings.anthropic_api_key))


async def run_worker_process(settings: Settings, *, heartbeat_path: Path = HEARTBEAT_FILE) -> None:
    """El proceso ``python -m kapataz.worker``: procesa la cola hasta SIGTERM."""
    engine = create_engine(settings.database_url)
    storage = build_file_storage(settings)
    # Uno para los tres indexados: el modelo se carga una sola vez.
    embeddings = build_embeddings(settings)
    try:
        await run_worker(
            build_procrastinate_app(procrastinate_conninfo(settings.database_url)),
            build_ingest_document(settings, engine, storage),
            SqlDatabaseProbe(engine),
            heartbeat_path=heartbeat_path,
            index=IndexHistoricalDocument(SqlAlchemyUnitOfWorkFactory(engine), embeddings),
            index_quote=IndexQuote(SqlAlchemyUnitOfWorkFactory(engine), embeddings),
            index_invoice=IndexInvoice(SqlAlchemyUnitOfWorkFactory(engine), embeddings),
            purge=PurgeExpiredConversations(SqlAlchemyUnitOfWorkFactory(engine), SystemClock()),
            expire=ExpireQuotes(SqlAlchemyUnitOfWorkFactory(engine), SystemClock()),
            purge_transcriptions=PurgeTranscriptions(
                SqlAlchemyUnitOfWorkFactory(engine), SystemClock()
            ),
            sweep_photos=SweepOrphanPhotos(storage, SystemClock()),
            send_email=build_send_account_email(settings, SqlAlchemyUnitOfWorkFactory(engine)),
            purge_access=PurgeAccessData(SqlAlchemyUnitOfWorkFactory(engine), SystemClock()),
            purge_files=PurgeAccountFiles(SqlAlchemyUnitOfWorkFactory(engine), storage),
            check_newest_opus=build_check_newest_opus(
                settings, SqlAlchemyUnitOfWorkFactory(engine)
            ),
        )
    finally:
        await engine.dispose()


def build_transcriber(settings: VoiceWorkerSettings, prompt: str) -> TranscriptionPort:
    """Whisper con ``VOICE_BACKEND=whisper``; si no, ``FakeTranscription`` (ADR-011, ADR-008).

    El modelo se carga aquí, al arrancar ``kapataz-voz``, tras comprobar su
    huella. Si no está, no es el fijado o el vocabulario de oficio (``prompt``)
    no cabe en su prompt inicial, el worker no arranca.

    En producción, ``kapataz-voz`` no arranca con ``fake`` (S9-06): devolvería
    un texto fijo a todo lo dictado. La comprobación va aquí y no en
    ``VoiceWorkerSettings``, de la que parte ``Settings``: la api y el worker
    general no transcriben y no llevan ``VOICE_BACKEND``.
    """
    if settings.app_env == "production" and settings.voice_backend == "fake":
        msg = "En producción kapataz-voz necesita VOICE_BACKEND=whisper (S9-06)."
        raise ValueError(msg)
    if settings.voice_backend == "fake" or settings.voice_model is None:
        return FakeTranscription()
    whisper = FasterWhisper.from_pinned(
        settings.voice_model,
        settings.voice_model_dir,
        cpu_threads=settings.voice_cpu_threads,
    )
    whisper.require_prompt_fits(prompt)
    return whisper


async def run_voice_worker_process(
    settings: VoiceWorkerSettings, *, heartbeat_path: Path = VOICE_HEARTBEAT_FILE
) -> None:
    """El proceso ``python -m kapataz.voice_worker`` (``kapataz-voz``): la voz, hasta SIGTERM."""
    engine = create_engine(settings.database_url)
    clock = SystemClock()
    audio_store = build_audio_store(settings)
    vocabulary = load_trade_vocabulary()
    try:
        await run_voice_worker(
            build_voice_procrastinate_app(procrastinate_conninfo(settings.database_url)),
            RunTranscription(
                SqlAlchemyUnitOfWorkFactory(engine),
                clock,
                audio_store,
                build_transcriber(settings, vocabulary),
                vocabulary,
            ),
            SweepOrphanAudio(audio_store, clock),
            SqlDatabaseProbe(engine),
            heartbeat_path=heartbeat_path,
        )
    finally:
        await engine.dispose()
