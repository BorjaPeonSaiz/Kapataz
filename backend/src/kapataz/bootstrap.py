"""Raíz de composición: decide qué adaptador va detrás de cada puerto (ADR-001).

Queda fuera del contrato de capas: es el único sitio que conoce a la vez la
configuración, los adaptadores concretos y los casos de uso.
"""

from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine

from kapataz.api.app import create_app
from kapataz.application.ai_usage.metering import (
    AiUsageMeter,
    AiUsagePolicy,
    MeteredInterpreter,
)
from kapataz.application.interpretation.account_dictionary import UnitOfWorkAccountDictionary
from kapataz.application.interpretation.interpreter import LlmDocumentInterpreter
from kapataz.application.ports.document_changes import DocumentChangeFeed
from kapataz.application.ports.email import EmailPort
from kapataz.application.ports.embeddings import EmbeddingPort
from kapataz.application.ports.file_storage import FileStoragePort
from kapataz.application.ports.ingestion import DocumentInterpreterPort
from kapataz.application.ports.llm import LlmPort
from kapataz.application.ports.persistence import DatabaseProbe, UnitOfWorkFactory
from kapataz.application.ports.pseudonymizer import PseudonymizerPort
from kapataz.application.ports.search import SearchPort
from kapataz.application.ports.security import PasswordHasher
from kapataz.application.ports.structured_llm import AiSettingsPort, StructuredLlmPort
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.services import AppServices
from kapataz.application.use_cases.admin.create_courtesy_account import CreateCourtesyAccount
from kapataz.application.use_cases.admin.reindex_account import ReindexAccount
from kapataz.application.use_cases.authenticate_session import AuthenticateSession
from kapataz.application.use_cases.check_health import CheckHealth
from kapataz.application.use_cases.documents.approve_document import ApproveDocument
from kapataz.application.use_cases.documents.correct_extraction import CorrectExtraction
from kapataz.application.use_cases.documents.exclude_document import ExcludeDocument
from kapataz.application.use_cases.documents.get_document import GetDocument
from kapataz.application.use_cases.documents.get_document_file import GetDocumentFile
from kapataz.application.use_cases.documents.import_documents import ImportDocuments
from kapataz.application.use_cases.documents.list_documents import ListDocuments
from kapataz.application.use_cases.documents.propose_customers import ProposeCustomers
from kapataz.application.use_cases.documents.reclassify_document import ReclassifyDocument
from kapataz.application.use_cases.documents.reopen_document import ReopenDocument
from kapataz.application.use_cases.documents.retry_document import RetryDocument
from kapataz.application.use_cases.documents.watch_document_progress import (
    WatchDocumentProgress,
)
from kapataz.application.use_cases.import_document import ImportDocument
from kapataz.application.use_cases.ingest_document import IngestDocument
from kapataz.application.use_cases.log_in import LogIn
from kapataz.application.use_cases.log_out import LogOut
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.application.use_cases.register_account import RegisterAccount
from kapataz.application.use_cases.search.index_document import IndexHistoricalDocument
from kapataz.application.use_cases.stream_chat_reply import StreamChatReply
from kapataz.application.use_cases.verification_links import VerificationLinkBuilder
from kapataz.application.use_cases.verify_email import VerifyEmail
from kapataz.domain.ai_usage.model import MonthlyTokenLimit
from kapataz.domain.clock import Clock
from kapataz.infrastructure.clock import SystemClock
from kapataz.infrastructure.email.fake_email import FakeEmail
from kapataz.infrastructure.email.smtp_email import SmtpEmail
from kapataz.infrastructure.embeddings.local_embeddings import LocalEmbeddings
from kapataz.infrastructure.llm.claude_chat import ClaudeLlm
from kapataz.infrastructure.llm.claude_structured import ClaudeStructuredLlm
from kapataz.infrastructure.llm.fake_llm import FakeLlm
from kapataz.infrastructure.llm.pending_interpreter import PendingInterpreter
from kapataz.infrastructure.logging.setup import configure_logging
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from kapataz.infrastructure.pdf.pdfplumber_reader import PdfPlumberReader
from kapataz.infrastructure.pdf.tesseract_ocr import TesseractOcr
from kapataz.infrastructure.persistence.database import SqlDatabaseProbe, create_engine
from kapataz.infrastructure.persistence.document_changes import PostgresDocumentChangeFeed
from kapataz.infrastructure.persistence.platform_settings import SqlAiSettings
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer
from kapataz.infrastructure.privacy.presidio_pseudonymizer import PresidioPseudonymizer
from kapataz.infrastructure.queue.worker_app import (
    HEARTBEAT_FILE,
    build_procrastinate_app,
    procrastinate_conninfo,
    run_worker,
)
from kapataz.infrastructure.search.hybrid_postgres_search import HybridPostgresSearch
from kapataz.infrastructure.security.argon2_hasher import Argon2PasswordHasher
from kapataz.infrastructure.settings import Settings
from kapataz.infrastructure.storage.local_file_storage import LocalFileStorage

# Pausa entre trozos del FakeLlm fuera de las pruebas, para que el streaming se vea.
FAKE_LLM_CHUNK_DELAY_SECONDS = 0.04


@dataclass(frozen=True, slots=True)
class Container:
    settings: Settings
    services: AppServices
    engine: AsyncEngine
    document_changes: PostgresDocumentChangeFeed | None = None
    # Búsqueda de trabajos parecidos (ADR-007). La usará la herramienta del
    # agente (Bloque 6); el modelo de la consulta se carga en la primera búsqueda.
    search: SearchPort | None = None

    async def aclose(self) -> None:
        if self.document_changes is not None:
            await self.document_changes.aclose()
        await self.engine.dispose()


def build_services(
    settings: Settings,
    *,
    uow_factory: UnitOfWorkFactory,
    database_probe: DatabaseProbe,
    clock: Clock,
    llm: LlmPort,
    email: EmailPort,
    subscriptions: SubscriptionPort,
    hasher: PasswordHasher,
    storage: FileStoragePort,
    document_changes: DocumentChangeFeed,
    pseudonymizer: PseudonymizerPort | None = None,
) -> AppServices:
    return AppServices(
        clock=clock,
        register_account=RegisterAccount(
            uow_factory,
            hasher,
            email,
            clock,
            settings.registration_policy,
            VerificationLinkBuilder(settings.public_base_url),
        ),
        verify_email=VerifyEmail(uow_factory, clock),
        log_in=LogIn(uow_factory, hasher, clock),
        log_out=LogOut(uow_factory, clock),
        authenticate_session=AuthenticateSession(uow_factory, clock),
        stream_chat_reply=StreamChatReply(
            llm,
            pseudonymizer or build_chat_pseudonymizer(settings),
            UnitOfWorkAccountDictionary(uow_factory),
            subscriptions,
        ),
        check_health=CheckHealth(database_probe, llm, settings.git_commit),
        import_documents=ImportDocuments(
            ImportDocument(uow_factory, storage, clock), subscriptions
        ),
        list_documents=ListDocuments(uow_factory),
        get_document=GetDocument(uow_factory),
        get_document_file=GetDocumentFile(uow_factory, storage),
        correct_extraction=CorrectExtraction(uow_factory, clock, subscriptions),
        approve_document=ApproveDocument(uow_factory, clock, subscriptions),
        exclude_document=ExcludeDocument(uow_factory, subscriptions),
        reopen_document=ReopenDocument(uow_factory, subscriptions),
        retry_document=RetryDocument(uow_factory, subscriptions),
        reclassify_document=ReclassifyDocument(uow_factory, subscriptions),
        propose_customers=ProposeCustomers(uow_factory),
        watch_document_progress=WatchDocumentProgress(uow_factory, document_changes),
    )


def build_llm(settings: Settings, ai_settings: AiSettingsPort) -> LlmPort:
    """El motor del chat. Con ``claude``, el modelo y el ``effort`` salen de ``platform_settings``.

    Fase 2.0 del Bloque 6: el chat con Claude aún no cuenta el uso ni respeta el
    límite de la cuenta (ADR-028); llega con el bucle del agente (fase 2.1).
    Hasta entonces, ``LLM_BACKEND=claude`` es solo para pruebas en local.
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
            return PresidioPseudonymizer()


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


def build_embeddings(settings: Settings) -> EmbeddingPort | None:
    """El modelo de embeddings en uso (ADR-007), sin cargarlo: se carga en el primer cálculo.

    Sin ``EMBEDDINGS_MODEL``, ninguno: la búsqueda va solo por texto y el
    indexado guarda solo el texto.
    """
    if settings.embeddings_model is None:
        return None
    return LocalEmbeddings.from_pinned(settings.embeddings_model, settings.embeddings_model_dir)


def build_container(settings: Settings) -> Container:
    engine = create_engine(settings.database_url)
    document_changes = PostgresDocumentChangeFeed(engine)
    services = build_services(
        settings,
        uow_factory=SqlAlchemyUnitOfWorkFactory(engine),
        database_probe=SqlDatabaseProbe(engine),
        clock=SystemClock(),
        llm=build_llm(settings, SqlAiSettings(engine)),
        email=build_email(settings),
        # Hasta el Bloque 10 (Stripe) toda cuenta tiene la suscripción activa.
        subscriptions=FakeSubscriptions(),
        hasher=Argon2PasswordHasher(),
        storage=build_file_storage(settings),
        document_changes=document_changes,
    )
    return Container(
        settings=settings,
        services=services,
        engine=engine,
        document_changes=document_changes,
        search=HybridPostgresSearch(engine, build_embeddings(settings)),
    )


@dataclass(frozen=True, slots=True)
class AdminContainer:
    """Casos de uso de ``kapataz-admin``, fuera de ``AppServices``: la API no los ve (S3-09)."""

    create_courtesy_account: CreateCourtesyAccount
    reindex_account: ReindexAccount
    engine: AsyncEngine

    async def aclose(self) -> None:
        await self.engine.dispose()


def build_admin_container(settings: Settings) -> AdminContainer:
    engine = create_engine(settings.database_url)
    uow_factory = SqlAlchemyUnitOfWorkFactory(engine)
    return AdminContainer(
        create_courtesy_account=CreateCourtesyAccount(
            uow_factory, Argon2PasswordHasher(), SystemClock()
        ),
        reindex_account=ReindexAccount(
            uow_factory, IndexHistoricalDocument(uow_factory, build_embeddings(settings))
        ),
        engine=engine,
    )


def build_app(settings: Settings | None = None) -> FastAPI:
    configure_logging()
    resolved = settings if settings is not None else Settings()
    container = build_container(resolved)
    return create_app(resolved, container.services, on_shutdown=container.aclose)


# ---------------------------------------------------------------- worker (ADR-026)


def build_file_storage(settings: Settings) -> FileStoragePort:
    return LocalFileStorage(settings.uploads_dir)


def build_interpreter(
    settings: Settings, engine: AsyncEngine, uow_factory: UnitOfWorkFactory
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
    meter = AiUsageMeter(
        uow_factory,
        clock,
        AiUsagePolicy(limit=MonthlyTokenLimit(settings.ai_monthly_token_limit)),
        ai_settings,
    )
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
    )


async def run_worker_process(settings: Settings, *, heartbeat_path: Path = HEARTBEAT_FILE) -> None:
    """El proceso ``python -m kapataz.worker``: procesa la cola hasta SIGTERM."""
    engine = create_engine(settings.database_url)
    try:
        await run_worker(
            build_procrastinate_app(procrastinate_conninfo(settings.database_url)),
            build_ingest_document(settings, engine, build_file_storage(settings)),
            SqlDatabaseProbe(engine),
            heartbeat_path=heartbeat_path,
            index=IndexHistoricalDocument(
                SqlAlchemyUnitOfWorkFactory(engine), build_embeddings(settings)
            ),
        )
    finally:
        await engine.dispose()
