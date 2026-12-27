"""Unidad de trabajo y repositorios (ADR-001, ADR-024)."""

from contextlib import AbstractAsyncContextManager
from datetime import datetime
from typing import Protocol
from uuid import UUID

from kapataz.application.ports.ai_usage import AiUsageRepository
from kapataz.application.ports.audit import AuditEventRepository
from kapataz.application.ports.billing_queries import BillingQueries
from kapataz.application.ports.conversation_retention import ConversationRetention
from kapataz.application.ports.documents import HistoricalRepository, SourceDocumentRepository
from kapataz.application.ports.ingestion import IngestionQueue
from kapataz.application.ports.invoice_book import InvoiceBookReader
from kapataz.application.ports.pending_actions import PendingActionRepository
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
from kapataz.domain.accounts.ai_notice import AiNoticeAcceptance
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.model import (
    AccountSpace,
    EmailVerification,
    Session,
    SessionId,
    Tenant,
    TenantId,
    User,
    UserId,
)


class AccountRepository(Protocol):
    """Repositorio de cuentas acotado.

    Es el único que lee las tablas globales sin RLS (``users``, ``sessions``,
    ``email_verifications``), porque se consultan antes de saber de qué cuenta
    se trata: al iniciar sesión o al validar la cookie (ADR-024).
    """

    async def add_tenant(self, tenant: Tenant) -> None:
        """Requiere la cuenta fijada en la transacción: ``tenants`` tiene RLS.

        Una cuenta normal se da de alta con ella misma fijada; un espacio de
        demostración, con su cuenta padre fijada (migración 0004).

        Lanza ``TenantAlreadyExistsError`` si ya hay una cuenta con ese id o la
        cuenta padre ya tiene espacio de demostración.
        """
        ...

    async def get_tenant(self, tenant_id: TenantId) -> Tenant | None:
        """La cuenta, si es la fijada en la transacción; si no, None (RLS)."""
        ...

    async def add_user(self, user: User) -> None:
        """Lanza ``EmailAlreadyRegisteredError`` si el email ya existe."""
        ...

    async def get_user_by_email(self, email: EmailAddress) -> User | None: ...

    async def get_user_for_update(self, user_id: UserId) -> User | None:
        """Bloquea la fila del usuario hasta el final de la transacción.

        Los cambios de contraseña y la verificación del email se ordenan con
        ella: el usuario se bloquea antes que sus enlaces.
        """
        ...

    async def set_password_hash(self, user_id: UserId, password_hash: str) -> None:
        """Solo lo llama ``replace_password``, que además revoca las sesiones."""
        ...

    async def mark_email_verified(self, user_id: UserId, at: datetime) -> None: ...

    async def accept_ai_notice(self, user_id: UserId, acceptance: AiNoticeAcceptance) -> None:
        """Guarda la aceptación. Si ya tenía esa versión, conserva la fecha primera."""
        ...

    async def add_email_verification(
        self, verification: EmailVerification, token_hash: str
    ) -> None: ...

    async def get_email_verification(self, token_hash: str) -> EmailVerification | None:
        """Sin bloquear: sirve para saber de qué usuario es antes de bloquearlo."""
        ...

    async def get_email_verification_for_update(self, token_hash: str) -> EmailVerification | None:
        """Bloquea la fila: dos peticiones con el mismo enlace no lo usan dos veces."""
        ...

    async def mark_email_verification_used(self, verification_id: UUID, at: datetime) -> None:
        """Lo da por usado y borra la contraseña que guardaba."""
        ...

    async def discard_pending_email_verifications(self, user_id: UserId, at: datetime) -> None:
        """Da por usados los enlaces pendientes del usuario y borra sus contraseñas."""
        ...

    async def add_session(self, session: Session, token_hash: str) -> None: ...

    async def get_session_with_user(self, token_hash: str) -> tuple[Session, User] | None: ...

    async def touch_session(self, session_id: SessionId, at: datetime) -> None: ...

    async def set_session_space(self, session_id: SessionId, space: AccountSpace) -> None:
        """Pasa la sesión a la cuenta del usuario o a su demostración (ADR-024)."""
        ...

    async def revoke_session(self, session_id: SessionId, at: datetime) -> None: ...

    async def revoke_all_sessions(self, user_id: UserId, at: datetime) -> None:
        """Revoca todas las sesiones activas del usuario."""
        ...

    async def first_user_id(self, tenant_id: TenantId) -> UserId | None:
        """El usuario más antiguo de la cuenta, o None si no tiene ninguno.

        Solo para las herramientas de operador que actúan en nombre de la
        cuenta (``seed_demo`` envía sus presupuestos como su usuario).
        """
        ...

    async def tenant_ids_with_users(self) -> tuple[TenantId, ...]:
        """Las cuentas que tienen algún usuario, por id; solo identificadores.

        Las tareas que recorren las cuentas una a una (la retención de las
        conversaciones) parten de aquí y fijan cada cuenta en su transacción.
        No incluye los espacios de demostración, que no tienen usuarios propios:
        quien los necesite los deriva con ``demo_tenant_id``.
        """
        ...


class UnitOfWork(Protocol):
    """Una transacción. Sin ``commit()`` explícito, todo se deshace al salir.

    Los repositorios de negocio trabajan en la cuenta fijada con ``set_tenant``
    (``repositories``).

    Si salta una regla que guarda la base de datos (factura emitida, histórico
    importado, versión enviada de un presupuesto, registro de eventos), al
    escribir o en ``commit()``, sale del bloque como su ``DatabaseRuleError``
    (``application.errors``), con su slug.
    """

    @property
    def accounts(self) -> AccountRepository: ...

    @property
    def professional(self) -> ProfessionalRepository: ...

    @property
    def customers(self) -> CustomerRepository: ...

    @property
    def catalog(self) -> CatalogRepository: ...

    @property
    def quotes(self) -> QuoteRepository: ...

    @property
    def invoices(self) -> InvoiceRepository: ...

    @property
    def payments(self) -> PaymentRepository: ...

    @property
    def series_counters(self) -> SeriesCounterRepository: ...

    @property
    def billing_chain(self) -> BillingChainRepository: ...

    @property
    def documents(self) -> SourceDocumentRepository: ...

    @property
    def historical(self) -> HistoricalRepository: ...

    @property
    def ingestion_queue(self) -> IngestionQueue:
        """Encola en esta transacción (ADR-026)."""
        ...

    @property
    def search_index(self) -> SearchIndexRepository:
        """Fragmentos y vectores de la cuenta fijada (ADR-007)."""
        ...

    @property
    def indexing_queue(self) -> IndexingQueue:
        """Encola el indexado en esta transacción (ADR-007, ADR-026)."""
        ...

    @property
    def ai_usage(self) -> AiUsageRepository:
        """Uso de IA de la cuenta fijada (ADR-028)."""
        ...

    @property
    def billing_queries(self) -> BillingQueries:
        """Consultas de lectura sobre emitidas e histórico de la cuenta fijada (ADR-017)."""
        ...

    @property
    def receivables(self) -> Receivables:
        """Listado de facturas de la cuenta fijada con su saldo (ADR-037)."""
        ...

    @property
    def invoice_book(self) -> InvoiceBookReader:
        """Las emitidas de la cuenta fijada, para exportarlas (RF-FA-09)."""
        ...

    @property
    def conversation_retention(self) -> ConversationRetention:
        """Borrado de lo que pasa del plazo de las conversaciones de la cuenta fijada."""
        ...

    @property
    def pending_actions(self) -> PendingActionRepository:
        """Propuestas del agente de la cuenta fijada (ADR-018)."""
        ...

    @property
    def audit_events(self) -> AuditEventRepository:
        """Registro de eventos de la cuenta fijada, en esta transacción (ADR-035)."""
        ...

    @property
    def transcriptions(self) -> TranscriptionRepository:
        """Transcripciones de la voz de la cuenta fijada (ADR-011)."""
        ...

    @property
    def transcription_queue(self) -> TranscriptionQueue:
        """Encola la transcripción en esta transacción (ADR-026)."""
        ...

    async def set_tenant(self, tenant_id: TenantId) -> None:
        """Fija la cuenta solo para esta transacción (``SET LOCAL``, ADR-024)."""
        ...

    async def commit(self) -> None: ...


class UnitOfWorkFactory(Protocol):
    def __call__(self) -> AbstractAsyncContextManager[UnitOfWork]: ...


class DatabaseProbe(Protocol):
    async def ping(self) -> bool:
        """``True`` si la base de datos responde; nunca lanza."""
        ...
