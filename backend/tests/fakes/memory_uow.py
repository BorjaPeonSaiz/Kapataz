"""Unidad de trabajo en memoria para las pruebas sin PostgreSQL.

Imita lo que importa de la real:

- la transacción se deshace si no hay commit;
- el email es único y el NIF de un cliente también, dentro de su cuenta;
- RLS: los repositorios de negocio exigen la cuenta fijada, no ven filas de
  otra cuenta y no escriben entidades de otra (``tenants`` igual, como su
  política);
- las claves foráneas compuestas: una factura cita un cliente y, si sale de
  un presupuesto, una versión de su cuenta; una rectificativa cita facturas de
  su cuenta, ya emitidas (KZF03). Donde la real lanza ``IntegrityError`` sin
  traducir, esta lanza ``MemoryIntegrityError``;
- los triggers: una factura emitida no se toca y la cadena no se bifurca;
- las facturas: los mismos errores y mensajes que ``SqlInvoiceRepository``, y
  ``mark_issued`` solo cambia la cabecera (las líneas no se tocan al emitir);
- los cobros salen en el orden de la consulta real: fecha de cobro, fecha de
  registro e id;
- los bloqueos: no bloquea nada, pero apunta en ``lock_log`` el orden en que
  se piden, para comprobar el orden de RN-F-07;
- la ingesta: el hash de contenido es único por cuenta (RF-IN-07), las
  extracciones solo se añaden y la cola guarda lo encolado al confirmar;
- el uso de IA (ADR-028): una petición cerrada no cambia y ``lock_account``
  se apunta en ``lock_log``;
- los presupuestos (ADR-034): el bloqueo optimista de ``save``
  (``QuoteModifiedError``), el número y el cliente que no cambian (KZQ01), una
  versión enviada que no se borra (KZQ02) ni se reescribe (la real no la
  vuelve a escribir), y ``next_number`` apunta su bloqueo en ``lock_log``;
- las compras (ADR-036): el NIF de un proveedor es único en su cuenta, una
  compra solo nace de un documento aprobado de su clase y, al confirmar, un
  documento aprobado tiene su histórico o su compra (KZF08);
- las búsquedas sin acentos ni mayúsculas, como ``customer_name_key``;
- el registro de eventos (ADR-035) solo se añade y se lee;
- el resultado de una propuesta solo se escribe al pasar de confirmada a
  ejecutada (KZR04).

Las pruebas de integración repiten los flujos contra PostgreSQL real.
"""

import difflib
import unicodedata
from collections.abc import AsyncIterator, Callable, Collection, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any, Protocol, cast
from uuid import UUID

from kapataz.application.errors import QuoteIdentityImmutableError, SentQuoteVersionImmutableError
from kapataz.application.ports.ai_usage import (
    AiUsageEntry,
    AiUsageRepository,
    AiUsageStatus,
    AiUsageTotals,
)
from kapataz.application.ports.audit import AuditEventRepository
from kapataz.application.ports.auth_throttle import AuthThrottleRepository
from kapataz.application.ports.billing_queries import BillingQueries, DateRange
from kapataz.application.ports.conversation_retention import ConversationRetention
from kapataz.application.ports.documents import (
    DocumentCursor,
    DocumentProgress,
    DocumentSummary,
    Historical,
    HistoricalRepository,
    SourceDocumentRepository,
)
from kapataz.application.ports.email import AccountEmailKind, AccountEmailQueue
from kapataz.application.ports.embeddings import EmbeddingModel, Vector
from kapataz.application.ports.ingestion import IngestionQueue
from kapataz.application.ports.invoice_book import InvoiceBookEntry, InvoiceBookReader
from kapataz.application.ports.pending_actions import PendingActionRepository, ProposalRef
from kapataz.application.ports.persistence import AccountRepository
from kapataz.application.ports.platform import AllowedEmail, PlatformChange, PlatformRepository
from kapataz.application.ports.purchase_queries import (
    PurchaseLineMatch,
    PurchaseQueries,
    PurchaseRef,
    PurchaseSummary,
    SupplierMatch,
)
from kapataz.application.ports.purchases import (
    PurchaseCursor,
    PurchaseListItem,
    PurchaseRepository,
    PurchaseUnitOfWork,
    SupplierRepository,
)
from kapataz.application.ports.receivables import (
    InvoiceCursor,
    InvoiceFilter,
    InvoiceListItem,
    InvoiceReference,
    OverdueSummary,
    Receivables,
)
from kapataz.application.ports.repositories import (
    BillingChainRepository,
    CatalogRepository,
    CustomerRepository,
    InvoiceRepository,
    PaymentRepository,
    ProfessionalRepository,
    QuoteCursor,
    QuoteListItem,
    QuoteRepository,
    SeriesCounter,
    SeriesCounterRepository,
    TenantMismatchError,
    TenantNotSetError,
)
from kapataz.application.ports.search import Chunk, IndexingQueue, SearchIndexRepository
from kapataz.application.ports.speech import TranscriptionQueue, TranscriptionRepository
from kapataz.domain.accounts.ai_notice import AiNoticeAcceptance
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.errors import (
    DemoSpaceUnavailableError,
    EmailAlreadyRegisteredError,
    TenantAlreadyExistsError,
)
from kapataz.domain.accounts.model import (
    AccountSpace,
    EmailVerification,
    PasswordReset,
    Session,
    SessionId,
    Tenant,
    TenantId,
    TenantKind,
    User,
    UserId,
)
from kapataz.domain.accounts.second_factor import LoginChallenge, SecondFactor
from kapataz.domain.accounts.throttling import KEPT_ON_RECOVERY, Attempts, ThrottleKey
from kapataz.domain.ai_usage.model import AiLimits, TokenCount
from kapataz.domain.assistant.ids import ConversationId, PendingActionId
from kapataz.domain.assistant.pending_action import PendingAction, PendingActionStatus
from kapataz.domain.audit.model import AuditEvent, AuditEventId
from kapataz.domain.billing.balance import (
    PaymentStatus,
    invoice_balance,
    standing_invoices,
    substitutions,
)
from kapataz.domain.billing.billing_record import BillingRecord
from kapataz.domain.billing.chain_audit import StoredChain, StoredRecord
from kapataz.domain.billing.codes import (
    BillingPhase,
    CorrectionType,
    InvoiceStatus,
    RecipientType,
)
from kapataz.domain.billing.errors import (
    InvoiceAlreadyIssuedError,
    InvoiceModifiedError,
    InvoiceNotFoundError,
    QuoteModifiedError,
)
from kapataz.domain.billing.ids import (
    BillingRecordId,
    InvoiceId,
    PaymentId,
    QuoteId,
    QuoteVersionId,
)
from kapataz.domain.billing.invoice import CorrectiveInvoice, Invoice
from kapataz.domain.billing.invoice_vat import is_outside_only, works_decision
from kapataz.domain.billing.money import sum_money
from kapataz.domain.billing.numbering import DocumentNumber, Series
from kapataz.domain.billing.payment import Payment
from kapataz.domain.billing.quantity import Percentage
from kapataz.domain.billing.quote import Quote, QuoteStatus, QuoteVersion
from kapataz.domain.catalog.concepts import DismissedSuggestion
from kapataz.domain.catalog.model import CatalogItem, CatalogItemId
from kapataz.domain.customers.errors import DuplicateCustomerTaxIdError
from kapataz.domain.customers.model import Customer, CustomerId
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.documents.content_hash import ContentHash
from kapataz.domain.documents.errors import DuplicateDocumentError
from kapataz.domain.documents.extraction import DocumentKind, Extraction
from kapataz.domain.documents.ids import (
    ExtractionId,
    HistoricalInvoiceId,
    HistoricalQuoteId,
    SourceDocumentId,
)
from kapataz.domain.documents.source_document import (
    DocumentOrigin,
    DocumentStatus,
    SourceDocument,
)
from kapataz.domain.errors import DataModifiedError
from kapataz.domain.former_data import FormerDatum
from kapataz.domain.platform.admin import PlatformAdmin, PlatformAdminId, PlatformSession
from kapataz.domain.platform.settings import PlatformSettings
from kapataz.domain.purchases.confirmation import PURCHASE_KINDS
from kapataz.domain.purchases.errors import DuplicateSupplierTaxIdError
from kapataz.domain.purchases.ids import SupplierId
from kapataz.domain.purchases.model import PurchaseDocument, PurchaseKind, PurchaseLine
from kapataz.domain.purchases.supplier import Supplier, SupplierTaxId
from kapataz.domain.purchases.totals import PurchaseTotals, purchase_totals
from kapataz.domain.settings.professional import Professional
from kapataz.domain.speech.errors import TranscriptionInProgressError
from kapataz.domain.speech.ids import TranscriptionId
from kapataz.domain.speech.transcription import (
    Transcription,
    TranscriptionFailure,
    TranscriptionStatus,
)
from tests.fakes.billing_queries import ScriptedBillingQueries
from tests.fakes.conversation_retention import ScriptedConversationRetention
from tests.fakes.memory_platform import MemoryPlatform, memory_limits

type CounterKey = tuple[TenantId, str, int]


@dataclass
class MemoryState:
    tenants: dict[TenantId, Tenant] = field(default_factory=dict)
    users: dict[UserId, User] = field(default_factory=dict)
    sessions: dict[SessionId, tuple[Session, str]] = field(default_factory=dict)
    # Con el resumen de su token, que falta hasta que el worker envía el enlace.
    verifications: dict[UUID, tuple[EmailVerification, str | None]] = field(default_factory=dict)
    password_resets: dict[UUID, tuple[PasswordReset, str | None]] = field(default_factory=dict)
    second_factors: dict[UserId, SecondFactor] = field(default_factory=dict)
    login_challenges: dict[UUID, tuple[LoginChallenge, str]] = field(default_factory=dict)
    # La plataforma (0036). Aquí el registro empieza abierto; en la app, cerrado (RN-13).
    platform_settings: dict[int, PlatformSettings] = field(
        default_factory=lambda: {1: PlatformSettings(registration_open=True)}
    )
    allowed_emails: dict[UUID, AllowedEmail] = field(default_factory=dict)
    platform_admins: dict[PlatformAdminId, PlatformAdmin] = field(default_factory=dict)
    # Por el resumen de su token.
    platform_sessions: dict[str, PlatformSession] = field(default_factory=dict)
    platform_changes: dict[int, PlatformChange] = field(default_factory=dict)
    # El límite propio de una cuenta (tenants.ai_token_limit).
    token_limits: dict[TenantId, int] = field(default_factory=dict)
    auth_throttles: dict[ThrottleKey, tuple[Attempts, datetime]] = field(default_factory=dict)
    # Emails de la cuenta encolados, en orden: (tipo, petición).
    queued_emails: dict[int, tuple[AccountEmailKind, UUID]] = field(default_factory=dict)
    professionals: dict[TenantId, Professional] = field(default_factory=dict)
    customers: dict[CustomerId, Customer] = field(default_factory=dict)
    catalog: dict[CatalogItemId, CatalogItem] = field(default_factory=dict)
    dismissed_suggestions: dict[tuple[TenantId, DismissedSuggestion], datetime] = field(
        default_factory=dict
    )
    quotes: dict[QuoteId, Quote] = field(default_factory=dict)
    invoices: dict[InvoiceId, Invoice] = field(default_factory=dict)
    payments: dict[PaymentId, Payment] = field(default_factory=dict)
    payment_voided_by: dict[PaymentId, UserId] = field(default_factory=dict)
    counters: dict[CounterKey, SeriesCounter] = field(default_factory=dict)
    chain_heads: dict[TenantId, BillingRecordId | None] = field(default_factory=dict)
    billing_records: dict[BillingRecordId, BillingRecord] = field(default_factory=dict)
    # Registro anterior de cada uno, como la columna previous_record_id.
    previous_records: dict[BillingRecordId, BillingRecordId | None] = field(default_factory=dict)
    documents: dict[SourceDocumentId, SourceDocument] = field(default_factory=dict)
    extractions: dict[ExtractionId, tuple[SourceDocumentId, Extraction]] = field(
        default_factory=dict
    )
    historical: dict[SourceDocumentId, Historical] = field(default_factory=dict)
    suppliers: dict[SupplierId, Supplier] = field(default_factory=dict)
    purchases: dict[SourceDocumentId, PurchaseDocument] = field(default_factory=dict)
    # Datos anteriores (0042), en orden: (cuenta, clase de dueño, dueño, dato).
    former_data: dict[tuple[TenantId, str, UUID, FormerDatum], None] = field(default_factory=dict)
    # Tareas de ingesta encoladas, en orden: (cuenta, documento).
    queued: dict[int, tuple[TenantId, SourceDocumentId]] = field(default_factory=dict)
    ai_usage: dict[UUID, "AiUsageRecord"] = field(default_factory=dict)
    pending_actions: dict[PendingActionId, PendingAction] = field(default_factory=dict)
    audit_events: dict[AuditEventId, AuditEvent] = field(default_factory=dict)
    # Índice de búsqueda: fragmentos de cada histórico (por su id) y de cada
    # presupuesto de la app (por el suyo), con sus vectores y su modelo.
    search_index: dict[UUID, "IndexedDocument"] = field(default_factory=dict)
    # Tareas de indexado encoladas, en orden: (cuenta, documento).
    queued_indexing: dict[int, tuple[TenantId, SourceDocumentId]] = field(default_factory=dict)
    # Lo mismo, de presupuestos enviados: (cuenta, presupuesto).
    queued_quote_indexing: dict[int, tuple[TenantId, QuoteId]] = field(default_factory=dict)
    # Y de facturas emitidas: (cuenta, factura).
    queued_invoice_indexing: dict[int, tuple[TenantId, InvoiceId]] = field(default_factory=dict)
    transcriptions: dict[TranscriptionId, Transcription] = field(default_factory=dict)
    # Transcripciones encoladas, en orden: (cuenta, transcripción).
    queued_transcriptions: dict[int, tuple[TenantId, TranscriptionId]] = field(default_factory=dict)
    # Carpetas de cuentas borradas que siguen en el disco (0038).
    file_purges: dict[TenantId, None] = field(default_factory=dict)

    def copy(self) -> "MemoryState":
        # Las entidades son inmutables: basta con copiar los diccionarios.
        return MemoryState(
            **{name: dict(value) for name, value in vars(self).items()},
        )


@dataclass(frozen=True)
class IndexedDocument:
    """Lo que guardan ``chunks`` y ``chunk_embeddings`` de un documento o un presupuesto."""

    tenant_id: TenantId
    chunks: tuple[Chunk, ...]
    vectors: tuple[Vector, ...] | None
    model: EmbeddingModel | None


@dataclass(frozen=True)
class AiUsageRecord:
    """Una fila de ``ai_usage``: la petición y, al cerrarse, su estado, modelo y tokens."""

    entry: AiUsageEntry
    status: AiUsageStatus = AiUsageStatus.PENDING
    model: str | None = None
    tokens: TokenCount = field(default_factory=TokenCount)
    finished_at: datetime | None = None

    @property
    def tenant_id(self) -> TenantId:
        return self.entry.tenant_id


class _HasTenant(Protocol):
    @property
    def tenant_id(self) -> TenantId: ...


class _Scoped:
    """Base de los repositorios de negocio: la cuenta fijada hace de RLS."""

    def __init__(self, state: MemoryState, uow: "MemoryUnitOfWork") -> None:
        self._s = state
        self._uow = uow

    @property
    def _tenant(self) -> TenantId:
        if self._uow.tenant_id is None:
            msg = "Repositorio de negocio sin cuenta fijada en la transacción."
            raise TenantNotSetError(msg)
        return self._uow.tenant_id

    def _check(self, tenant_id: TenantId) -> None:
        if tenant_id != self._tenant:
            msg = "RLS: la entidad no es de la cuenta fijada (WITH CHECK)."
            raise TenantMismatchError(msg)

    def _visible[T: _HasTenant](self, entity: T | None) -> T | None:
        if entity is None or entity.tenant_id != self._tenant:
            return None
        return entity


def _find_version(
    state: MemoryState, tenant_id: TenantId, version_id: QuoteVersionId
) -> QuoteVersion | None:
    """Versión de un presupuesto de la cuenta, como la FK compuesta y RLS."""
    for quote in state.quotes.values():
        if quote.tenant_id != tenant_id:
            continue
        for version in quote.versions:
            if version.id == version_id:
                return version
    return None


class MemoryAccounts:
    def __init__(self, state: MemoryState, uow: "MemoryUnitOfWork") -> None:
        self._s = state
        self._uow = uow

    async def add_tenant(self, tenant: Tenant) -> None:
        if tenant.kind is TenantKind.DEMO:
            # Como el trigger tenants_check_hierarchy y la política
            # demo_space_from_parent (0004): el padre es la cuenta fijada y es
            # normal, y no tiene ya otro espacio.
            parent = (
                None
                if tenant.parent_tenant_id is None or tenant.parent_tenant_id != self._uow.tenant_id
                else self._s.tenants.get(tenant.parent_tenant_id)
            )
            if parent is None or parent.kind is TenantKind.DEMO:
                msg = "La cuenta padre no existe, no es la fijada o no es normal (KZF14)."
                raise PermissionError(msg)
            if any(t.parent_tenant_id == parent.id for t in self._s.tenants.values()):
                msg = "La cuenta padre ya tiene espacio de demostración."
                raise TenantAlreadyExistsError(msg)
        elif self._uow.tenant_id != tenant.id:
            msg = "RLS: la cuenta fijada no coincide con la fila (WITH CHECK)."
            raise PermissionError(msg)
        if tenant.id in self._s.tenants:
            msg = "Ya hay una cuenta con ese id."
            raise TenantAlreadyExistsError(msg)
        self._s.tenants[tenant.id] = tenant

    async def get_tenant(self, tenant_id: TenantId) -> Tenant | None:
        # Como la política de tenants: solo se ve la cuenta fijada.
        if self._uow.tenant_id != tenant_id:
            return None
        return self._s.tenants.get(tenant_id)

    async def finish_demo_load(self, tenant_id: TenantId, since: datetime) -> bool:
        tenant = await self.get_tenant(tenant_id)
        if tenant is None or tenant.demo_loading_since != since:
            return False
        self._s.tenants[tenant_id] = replace(tenant, demo_loading_since=None)
        return True

    async def add_user(self, user: User) -> None:
        if any(u.email == user.email for u in self._s.users.values()):
            msg = "Email ya registrado."
            raise EmailAlreadyRegisteredError(msg)
        self._s.users[user.id] = user

    async def get_user_by_email(self, email: EmailAddress) -> User | None:
        return next((u for u in self._s.users.values() if u.email == email.value), None)

    async def get_user(self, user_id: UserId) -> User | None:
        return self._s.users.get(user_id)

    async def get_user_for_update(self, user_id: UserId) -> User | None:
        return self._s.users.get(user_id)

    async def set_password_hash(self, user_id: UserId, password_hash: str) -> None:
        self._s.users[user_id] = replace(self._s.users[user_id], password_hash=password_hash)

    async def mark_email_verified(self, user_id: UserId, at: datetime) -> None:
        user = self._s.users[user_id]
        if user.email_verified_at is None:
            self._s.users[user_id] = replace(user, email_verified_at=at)

    async def accept_ai_notice(self, user_id: UserId, acceptance: AiNoticeAcceptance) -> None:
        user = self._s.users[user_id]
        if user.ai_notice is None or user.ai_notice.version != acceptance.version:
            self._s.users[user_id] = replace(user, ai_notice=acceptance)

    async def get_second_factor(self, user_id: UserId) -> SecondFactor | None:
        return self._s.second_factors.get(user_id)

    async def save_second_factor(self, user_id: UserId, factor: SecondFactor | None) -> None:
        if factor is None:
            self._s.second_factors.pop(user_id, None)
        else:
            self._s.second_factors[user_id] = factor

    async def add_login_challenge(self, challenge: LoginChallenge, token_hash: str) -> None:
        self._s.login_challenges[challenge.id] = (challenge, token_hash)

    async def get_login_challenge(self, token_hash: str) -> LoginChallenge | None:
        return next((c for c, h in self._s.login_challenges.values() if h == token_hash), None)

    async def set_login_challenge_failures(self, challenge_id: UUID, failures: int) -> None:
        challenge, token_hash = self._s.login_challenges[challenge_id]
        self._s.login_challenges[challenge_id] = (
            replace(challenge, failures=failures),
            token_hash,
        )

    async def delete_login_challenge(self, challenge_id: UUID) -> None:
        self._s.login_challenges.pop(challenge_id, None)

    async def delete_login_challenges(self, user_id: UserId) -> None:
        for key, (challenge, _) in list(self._s.login_challenges.items()):
            if challenge.user_id == user_id:
                del self._s.login_challenges[key]

    async def add_email_verification(self, verification: EmailVerification) -> None:
        self._s.verifications[verification.id] = (verification, None)

    async def get_email_verification(self, token_hash: str) -> EmailVerification | None:
        return next((v for v, h in self._s.verifications.values() if h == token_hash), None)

    async def get_email_verification_for_update(self, request_id: UUID) -> EmailVerification | None:
        found = self._s.verifications.get(request_id)
        return None if found is None else found[0]

    async def issue_email_verification(
        self, request_id: UUID, token_hash: str, expires_at: datetime
    ) -> None:
        verification, _ = self._s.verifications[request_id]
        self._s.verifications[request_id] = (
            replace(verification, expires_at=expires_at),
            token_hash,
        )

    async def lock_pending_email_verifications(self, email: EmailAddress) -> frozenset[UUID]:
        return frozenset(
            v.id
            for v, _ in self._s.verifications.values()
            if v.email == email.value and v.used_at is None
        )

    async def close_email_verifications(self, email: EmailAddress, at: datetime) -> None:
        for key in await self.lock_pending_email_verifications(email):
            verification, token_hash = self._s.verifications[key]
            self._s.verifications[key] = (
                replace(verification, used_at=at, expires_at=at, password_hash=None),
                token_hash,
            )

    async def add_password_reset(self, reset: PasswordReset) -> None:
        self._s.password_resets[reset.id] = (reset, None)

    async def get_password_reset(self, token_hash: str) -> PasswordReset | None:
        return next((r for r, h in self._s.password_resets.values() if h == token_hash), None)

    async def get_password_reset_for_update(self, request_id: UUID) -> PasswordReset | None:
        found = self._s.password_resets.get(request_id)
        return None if found is None else found[0]

    async def issue_password_reset(
        self, request_id: UUID, token_hash: str, expires_at: datetime
    ) -> None:
        reset, _ = self._s.password_resets[request_id]
        self._s.password_resets[request_id] = (replace(reset, expires_at=expires_at), token_hash)

    async def close_password_resets(self, user_id: UserId, at: datetime) -> None:
        for key, (reset, token_hash) in list(self._s.password_resets.items()):
            if reset.user_id == user_id and reset.used_at is None:
                self._s.password_resets[key] = (
                    replace(reset, used_at=at, expires_at=at),
                    token_hash,
                )

    async def purge_access_requests(self, before: datetime) -> int:
        verifications = [k for k, (v, _) in self._s.verifications.items() if v.expires_at < before]
        resets = [k for k, (r, _) in self._s.password_resets.items() if r.expires_at < before]
        challenges = [k for k, (c, _) in self._s.login_challenges.items() if c.expires_at < before]
        for key in verifications:
            del self._s.verifications[key]
        for key in challenges:
            del self._s.login_challenges[key]
        for key in resets:
            del self._s.password_resets[key]
        return len(verifications) + len(resets) + len(challenges)

    async def add_session(self, session: Session, token_hash: str) -> None:
        self._s.sessions[session.id] = (session, token_hash)

    async def get_session_with_user(self, token_hash: str) -> tuple[Session, User] | None:
        for session, stored_hash in self._s.sessions.values():
            if stored_hash == token_hash:
                return session, self._s.users[session.user_id]
        return None

    async def set_session_space(self, session_id: SessionId, space: AccountSpace) -> None:
        session, token_hash = self._s.sessions[session_id]
        self._s.sessions[session_id] = (replace(session, space=space), token_hash)

    async def touch_session(self, session_id: SessionId, at: datetime) -> None:
        session, token_hash = self._s.sessions[session_id]
        self._s.sessions[session_id] = (replace(session, last_seen_at=at), token_hash)

    async def revoke_session(self, session_id: SessionId, at: datetime) -> None:
        session, token_hash = self._s.sessions[session_id]
        if session.revoked_at is None:
            self._s.sessions[session_id] = (replace(session, revoked_at=at), token_hash)

    async def revoke_all_sessions(
        self, user_id: UserId, at: datetime, *, keep: SessionId | None = None
    ) -> None:
        for session_id, (session, token_hash) in list(self._s.sessions.items()):
            if session.user_id == user_id and session.revoked_at is None and session_id != keep:
                self._s.sessions[session_id] = (replace(session, revoked_at=at), token_hash)

    async def active_sessions(self, user_id: UserId, now: datetime) -> tuple[Session, ...]:
        found = [s for s, _ in self._s.sessions.values() if s.user_id == user_id]
        found.sort(key=lambda s: s.last_seen_at, reverse=True)
        return tuple(s for s in found if s.is_active(now))

    async def first_user_id(self, tenant_id: TenantId) -> UserId | None:
        users = sorted(
            (u for u in self._s.users.values() if u.tenant_id == tenant_id),
            key=lambda u: (u.created_at, u.id),
        )
        return users[0].id if users else None

    async def tenant_ids_with_users(self) -> tuple[TenantId, ...]:
        return tuple(sorted({user.tenant_id for user in self._s.users.values()}))

    async def delete_account_data(self, tenant_id: TenantId) -> None:
        # Como delete_account_data (0038).
        account = self._uow.tenant_id
        tenant = self._s.tenants.get(tenant_id)
        if account is None or tenant is None or not tenant.is_demo_of(account):
            msg = "La cuenta no tiene datos de ejemplo."
            raise DemoSpaceUnavailableError(msg)
        for session_id, (session, token_hash) in self._s.sessions.items():
            if self._s.users[session.user_id].tenant_id == account:
                left = replace(session, space=AccountSpace.OWN)
                self._s.sessions[session_id] = (left, token_hash)
        for entry_id, row in self._s.ai_usage.items():
            if row.tenant_id == tenant_id:
                self._s.ai_usage[entry_id] = _moved_usage(row, account)
        for transcription_id, dictated in self._s.transcriptions.items():
            if dictated.tenant_id == tenant_id:
                self._s.transcriptions[transcription_id] = _moved_dictation(dictated, account)
        for document_id in [d.id for d in self._s.documents.values() if d.tenant_id == tenant_id]:
            _delete_extractions(self._s, document_id)
        for rows in vars(self._s).values():
            for key in [key for key, row in rows.items() if tenant_id in _tenants_of(key, row)]:
                del rows[key]
        self._s.file_purges[tenant_id] = None

    async def pending_file_purges(self) -> tuple[TenantId, ...]:
        return tuple(self._s.file_purges)

    async def has_pending_file_purge(self, tenant_id: TenantId) -> bool:
        return tenant_id in self._s.file_purges

    async def finish_file_purge(self, tenant_id: TenantId) -> bool:
        if tenant_id not in self._s.file_purges:
            return False
        del self._s.file_purges[tenant_id]
        return True


def _tenants_of(key: object, row: object) -> tuple[object, ...]:
    """Las cuentas que nombra una fila del estado: en su clave, en sus partes o en su campo."""
    keys = key if isinstance(key, tuple) else (key,)
    parts = row if isinstance(row, tuple) else ()
    return (*keys, *parts, getattr(row, "tenant_id", None))


def _moved_usage(row: "AiUsageRecord", account: TenantId) -> "AiUsageRecord":
    entry = replace(row.entry, tenant_id=account, source_document_id=None, agent_run_id=None)
    if row.status is not AiUsageStatus.PENDING:
        return replace(row, entry=entry)
    # PostgreSQL no cuenta las abandonadas; aquí no hay hora de la base de datos y cuentan todas.
    reserved = TokenCount(input_tokens=row.entry.reserved_tokens)
    return AiUsageRecord(entry, AiUsageStatus.FAILED, None, reserved, row.entry.started_at)


def _moved_dictation(dictated: Transcription, account: TenantId) -> Transcription:
    moved = replace(dictated, tenant_id=account, text=None)
    if moved.finished_at is not None:
        return moved
    return replace(moved, status=TranscriptionStatus.CANCELLED, finished_at=moved.created_at)


def _delete_extractions(state: MemoryState, document_id: SourceDocumentId) -> None:
    for extraction_id, (owner, _) in list(state.extractions.items()):
        if owner == document_id:
            del state.extractions[extraction_id]


class MemoryAuthThrottles:
    def __init__(self, state: MemoryState) -> None:
        self._s = state

    async def lock(self, key: ThrottleKey, at: datetime) -> Attempts:
        attempts, _ = self._s.auth_throttles.get(key, ((), at))
        self._s.auth_throttles[key] = (attempts, at)
        return attempts

    async def save(self, key: ThrottleKey, attempts: Attempts, at: datetime) -> None:
        if attempts:
            self._s.auth_throttles[key] = (attempts, at)
        else:
            self._s.auth_throttles.pop(key, None)

    async def clear_email(self, email_hash: str) -> None:
        for key in [
            k
            for k in self._s.auth_throttles
            if k.email_hash == email_hash and k.scope not in KEPT_ON_RECOVERY
        ]:
            del self._s.auth_throttles[key]

    async def purge(self, before: datetime) -> int:
        old = [key for key, (_, at) in self._s.auth_throttles.items() if at < before]
        for key in old:
            del self._s.auth_throttles[key]
        return len(old)


class MemoryAccountEmails:
    def __init__(self, state: MemoryState) -> None:
        self._s = state

    async def enqueue(self, kind: AccountEmailKind, reference: UUID) -> None:
        self._s.queued_emails[max(self._s.queued_emails, default=0) + 1] = (kind, reference)


class MemoryProfessional(_Scoped):
    def __init__(self, state: MemoryState, uow: "MemoryUnitOfWork") -> None:
        super().__init__(state, uow)
        self.former = MemoryFormerData[TenantId](state, uow, "professional")

    async def get(self) -> Professional | None:
        return self._visible(self._s.professionals.get(self._tenant))

    async def save(self, professional: Professional) -> Professional:
        self._check(professional.tenant_id)
        current = await self.get()
        if current is not None and current.lock_version != professional.lock_version:
            msg = "Los datos del profesional han cambiado desde que se leyeron."
            raise DataModifiedError(msg)
        saved = replace(professional, lock_version=professional.lock_version + 1)
        self._s.professionals[professional.tenant_id] = saved
        return saved


class MemoryFormerData[OwnerId: UUID](_Scoped):
    def __init__(self, state: MemoryState, uow: "MemoryUnitOfWork", owner: str) -> None:
        super().__init__(state, uow)
        self._owner = owner

    async def remember(self, owner_id: OwnerId, data: Collection[FormerDatum]) -> None:
        for datum in data:
            self._s.former_data.setdefault((self._tenant, self._owner, owner_id, datum))

    async def of(self, owner_id: OwnerId) -> tuple[FormerDatum, ...]:
        return tuple(key[3] for key in self._keys() if key[2] == owner_id)

    async def recent(self, *, limit: int | None) -> tuple[FormerDatum, ...]:
        return tuple(key[3] for key in self._keys())[:limit]

    async def forget(self, data: Collection[FormerDatum]) -> tuple[OwnerId, ...]:
        found = [key for key in self._keys() if key[3] in data]
        for key in found:
            del self._s.former_data[key]
        return tuple(cast("OwnerId", key[2]) for key in found)

    def forget_owner(self, owner_id: OwnerId) -> None:
        """La cascada de la clave foránea."""
        for key in [key for key in self._keys() if key[2] == owner_id]:
            del self._s.former_data[key]

    def _keys(self) -> list[tuple[TenantId, str, UUID, FormerDatum]]:
        mine = (self._tenant, self._owner)
        return [key for key in reversed(self._s.former_data) if key[:2] == mine]


class MemoryCustomers(_Scoped):
    def __init__(self, state: MemoryState, uow: "MemoryUnitOfWork") -> None:
        super().__init__(state, uow)
        self.former = MemoryFormerData[CustomerId](state, uow, "customer")

    async def add(self, customer: Customer) -> None:
        self._check(customer.tenant_id)
        self._check_tax_id(customer)
        self._s.customers[customer.id] = customer

    async def save(self, customer: Customer) -> Customer:
        self._check(customer.tenant_id)
        current = await self.get(customer.id)
        if current is None or current.lock_version != customer.lock_version:
            msg = "El cliente ha cambiado desde que se leyó."
            raise DataModifiedError(msg)
        self._check_tax_id(customer)
        saved = replace(customer, lock_version=customer.lock_version + 1)
        self._s.customers[customer.id] = saved
        return saved

    def _check_tax_id(self, customer: Customer) -> None:
        if customer.tax_id is not None and any(
            c.id != customer.id
            and c.tenant_id == customer.tenant_id
            and c.tax_id == customer.tax_id
            for c in self._s.customers.values()
        ):
            msg = "Ya hay un cliente con ese NIF."
            raise DuplicateCustomerTaxIdError(msg)

    async def get(self, customer_id: CustomerId) -> Customer | None:
        return self._visible(self._s.customers.get(customer_id))

    async def get_by_tax_id(self, tax_id: TaxId) -> Customer | None:
        return next(
            (
                c
                for c in self._s.customers.values()
                if c.tenant_id == self._tenant and c.tax_id == tax_id
            ),
            None,
        )

    async def find_similar_by_name(
        self, name: str, *, min_similarity: float, limit: int
    ) -> tuple[Customer, ...]:
        # Aproximación sin trigramas: la de verdad la prueban las de integración.
        scored = [
            (difflib.SequenceMatcher(None, c.name.lower(), name.lower()).ratio(), c)
            for c in self._s.customers.values()
            if c.tenant_id == self._tenant
        ]
        ranked = sorted((pair for pair in scored if pair[0] >= min_similarity), key=lambda p: -p[0])
        return tuple(c for _, c in ranked[:limit])

    async def list_all(self, *, limit: int) -> tuple[Customer, ...]:
        own = [c for c in self._s.customers.values() if c.tenant_id == self._tenant]
        return tuple(sorted(own, key=lambda c: (c.created_at, c.id))[:limit])

    async def search(self, text: str | None, *, limit: int) -> tuple[Customer, ...]:
        if limit < 1:
            msg = "Se pide al menos un cliente."
            raise ValueError(msg)
        own = [
            c
            for c in self._s.customers.values()
            if c.tenant_id == self._tenant and (not text or _key(text) in _key(c.name))
        ]
        return tuple(sorted(own, key=lambda c: (_key(c.name), c.id))[:limit])


# Parecido mínimo de un nombre, como la similitud de trigramas de la base de datos.
_NAME_RATIO = 0.6


def _key(value: str) -> str:
    """Como ``customer_name_key``: sin acentos y en minúsculas."""
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(char for char in decomposed if not unicodedata.combining(char)).lower()


class MemoryDocuments(_Scoped):
    async def add(self, document: SourceDocument) -> None:
        self._check(document.tenant_id)
        existing = await self.find_by_hash(document.content_hash)
        if existing is not None:
            raise DuplicateDocumentError(existing.id, existing.uploaded_at)
        self._s.documents[document.id] = document

    async def get(self, document_id: SourceDocumentId) -> SourceDocument | None:
        return self._visible(self._s.documents.get(document_id))

    async def get_for_update(self, document_id: SourceDocumentId) -> SourceDocument | None:
        self._uow.lock_log.append(f"documento:{document_id}")
        return await self.get(document_id)

    async def find_by_hash(self, content_hash: ContentHash) -> SourceDocument | None:
        return next(
            (
                d
                for d in self._s.documents.values()
                if d.tenant_id == self._tenant and d.content_hash == content_hash
            ),
            None,
        )

    async def find_duplicate(self, document: SourceDocument) -> SourceDocumentId | None:
        key = document.duplicate_key
        found = [
            other
            for other in self._s.documents.values()
            if key is not None
            and other.tenant_id == self._tenant
            and other.id != document.id
            and other.duplicate_key == key
            and (
                other.status is DocumentStatus.APPROVED
                or (
                    other.is_in_review
                    and (other.uploaded_at, other.id) < (document.uploaded_at, document.id)
                )
            )
        ]
        return min(found, key=lambda d: (d.uploaded_at, d.id)).id if found else None

    async def save(self, document: SourceDocument) -> None:
        self._check(document.tenant_id)
        if await self.get(document.id) is None:
            msg = "El documento no existe en la cuenta."
            raise LookupError(msg)
        extraction = document.extraction
        if extraction is not None and extraction.id not in self._s.extractions:
            self._s.extractions[extraction.id] = (document.id, extraction)
        self._s.documents[document.id] = document

    async def delete(self, document_id: SourceDocumentId) -> None:
        # Como la política only_never_approved (0038).
        document = await self.get(document_id)
        if document is None or document.status not in {
            DocumentStatus.DISCARDED,
            DocumentStatus.FAILED,
        }:
            msg = "El documento no existe en la cuenta o no se puede borrar."
            raise LookupError(msg)
        _delete_extractions(self._s, document_id)
        # ON DELETE SET NULL: su uso de IA sigue contando, sin el documento.
        for entry_id, row in self._s.ai_usage.items():
            if row.entry.source_document_id == document_id:
                entry = replace(row.entry, source_document_id=None)
                self._s.ai_usage[entry_id] = replace(row, entry=entry)
        del self._s.documents[document_id]

    async def progress(
        self, document_ids: Collection[SourceDocumentId]
    ) -> tuple[DocumentProgress, ...]:
        visible = [self._visible(self._s.documents.get(i)) for i in document_ids]
        return tuple(
            DocumentProgress(d.id, d.status, d.kind, d.discarded_as, d.failure)
            for d in visible
            if d is not None
        )

    async def list_page(
        self,
        *,
        statuses: frozenset[DocumentStatus] | None,
        kinds: frozenset[DocumentKind] | None = None,
        after: DocumentCursor | None,
        limit: int,
    ) -> tuple[DocumentSummary, ...]:
        own = [
            d
            for d in self._s.documents.values()
            if d.tenant_id == self._tenant
            and (not statuses or d.status in statuses)
            and (not kinds or d.kind in kinds)
            and (after is None or (d.uploaded_at, d.id) < (after.uploaded_at, after.id))
        ]
        newest = sorted(own, key=lambda d: (d.uploaded_at, d.id), reverse=True)[:limit]
        return tuple(
            DocumentSummary(
                d.id,
                d.filename,
                d.status,
                d.kind,
                d.discarded_as,
                d.failure,
                d.uploaded_at,
                d.approved_at,
                extraction=d.extraction,
                suspicious_content=d.suspicious_content,
                origin=d.origin,
                issuer_doubt=d.issuer_doubt,
                duplicate_of=d.duplicate_of,
            )
            for d in newest
        )

    async def has_photos(self) -> bool:
        return any(
            d.tenant_id == self._tenant and d.origin is DocumentOrigin.PHOTO
            for d in self._s.documents.values()
        )


class MemoryHistorical(_Scoped):
    async def add(self, historical: Historical) -> None:
        self._check(historical.tenant_id)
        self._s.historical[historical.source_document_id] = historical

    async def get_for_document(self, document_id: SourceDocumentId) -> Historical | None:
        historical = self._s.historical.get(document_id)
        if historical is None or historical.tenant_id != self._tenant:
            return None
        return historical

    async def delete_for_document(self, document_id: SourceDocumentId) -> None:
        historical = self._s.historical.get(document_id)
        if historical is not None and self._visible(historical) is not None:
            del self._s.historical[document_id]
            # ON DELETE CASCADE: los fragmentos y sus vectores se van con él (RN-08).
            self._s.search_index.pop(historical.id, None)

    async def reassign_customer(self, from_customer: CustomerId, to_customer: CustomerId) -> int:
        changed = [
            h
            for h in self._s.historical.values()
            if h.tenant_id == self._tenant and h.customer_id == from_customer
        ]
        for historical in changed:
            self._s.historical[historical.source_document_id] = replace(
                historical, customer_id=to_customer
            )
        return len(changed)


class MemorySuppliers(_Scoped):
    def __init__(self, state: MemoryState, uow: "MemoryUnitOfWork") -> None:
        super().__init__(state, uow)
        self.former = MemoryFormerData[SupplierId](state, uow, "supplier")

    async def add(self, supplier: Supplier) -> None:
        self._check(supplier.tenant_id)
        if supplier.tax_id is not None and await self.get_by_tax_id(supplier.tax_id) is not None:
            raise DuplicateSupplierTaxIdError("Ya hay un proveedor con ese NIF.")
        self._s.suppliers[supplier.id] = supplier

    async def save(self, supplier: Supplier) -> Supplier:
        self._check(supplier.tenant_id)
        current = await self.get(supplier.id)
        if current is None or current.lock_version != supplier.lock_version:
            raise DataModifiedError("El proveedor ha cambiado desde que se leyó.")
        if supplier.tax_id is not None:
            same = await self.get_by_tax_id(supplier.tax_id)
            if same is not None and same.id != supplier.id:
                raise DuplicateSupplierTaxIdError("Ya hay un proveedor con ese NIF.")
        saved = replace(supplier, lock_version=supplier.lock_version + 1)
        self._s.suppliers[supplier.id] = saved
        return saved

    async def delete(self, supplier_id: SupplierId) -> None:
        if await self.get(supplier_id) is None:
            return
        if any(p.supplier_id == supplier_id for p in self._s.purchases.values()):
            raise MemoryIntegrityError("El proveedor tiene compras (clave foránea).")
        del self._s.suppliers[supplier_id]
        self.former.forget_owner(supplier_id)

    async def lock_all(self) -> None:
        return None

    async def get_for_update(self, supplier_id: SupplierId) -> Supplier | None:
        return await self.get(supplier_id)

    async def get(self, supplier_id: SupplierId) -> Supplier | None:
        return self._visible(self._s.suppliers.get(supplier_id))

    async def get_by_tax_id(self, tax_id: SupplierTaxId) -> Supplier | None:
        return next((s for s in self._own() if s.tax_id == tax_id), None)

    async def find_similar_by_name(
        self, name: str, *, min_similarity: float, limit: int
    ) -> tuple[Supplier, ...]:
        # Aproximación sin trigramas, como la de los clientes.
        scored = [
            (difflib.SequenceMatcher(None, _key(s.name), _key(name)).ratio(), s)
            for s in self._own()
        ]
        ranked = sorted((pair for pair in scored if pair[0] >= min_similarity), key=lambda p: -p[0])
        return tuple(s for _, s in ranked[:limit])

    async def search(
        self, text: str | None, *, tax_id: SupplierTaxId | None, limit: int
    ) -> tuple[Supplier, ...]:
        found = [
            s
            for s in self._own()
            if text is None
            or _key(text) in _key(s.name)
            or (tax_id is not None and s.tax_id == tax_id)
        ]
        return tuple(sorted(found, key=lambda s: (_key(s.name), s.id))[:limit])

    async def list_all(self, *, limit: int) -> tuple[Supplier, ...]:
        return tuple(sorted(self._own(), key=lambda s: (s.created_at, s.id))[:limit])

    def _own(self) -> list[Supplier]:
        return [s for s in self._s.suppliers.values() if s.tenant_id == self._tenant]


class MemoryPurchases(_Scoped):
    async def add(self, purchase: PurchaseDocument) -> None:
        self._check(purchase.tenant_id)
        document = self._visible(self._s.documents.get(purchase.source_document_id))
        if (
            document is None
            or document.status is not DocumentStatus.APPROVED
            or document.kind is None
            or PURCHASE_KINDS.get(document.kind) is not purchase.kind
        ):
            msg = "RN-08: una compra solo nace de un documento aprobado de su clase (KZF08)."
            raise MemoryIntegrityError(msg)
        if self._visible(self._s.suppliers.get(purchase.supplier_id)) is None:
            raise DataModifiedError("El proveedor ha cambiado desde que se leyó.")
        self._s.purchases[purchase.source_document_id] = purchase

    async def count_for_supplier(self, supplier_id: SupplierId) -> int:
        return len(self._filtered(supplier_id, None))

    async def move_to_supplier(self, source: SupplierId, target: SupplierId) -> None:
        for purchase in self._filtered(source, None):
            self._s.purchases[purchase.source_document_id] = replace(purchase, supplier_id=target)

    async def get_for_document(self, document_id: SourceDocumentId) -> PurchaseDocument | None:
        return self._visible(self._s.purchases.get(document_id))

    async def page(
        self,
        *,
        supplier_id: SupplierId | None,
        kind: PurchaseKind | None,
        period: DateRange | None,
        after: PurchaseCursor | None,
        limit: int,
    ) -> tuple[PurchaseListItem, ...]:
        items = [
            PurchaseListItem(
                id=p.id,
                source_document_id=p.source_document_id,
                supplier_id=p.supplier_id,
                supplier_name=self._s.suppliers[p.supplier_id].name,
                kind=p.kind,
                number=p.number,
                issue_date=p.issue_date,
                printed_total=p.printed_total,
            )
            for p in self._filtered(supplier_id, period)
            if (kind is None or p.kind is kind)
            and (after is None or (p.issue_date, p.id) < (after.issue_date, after.id))
        ]
        return tuple(sorted(items, key=lambda i: (i.issue_date, i.id), reverse=True)[:limit])

    async def totals(
        self, *, supplier_id: SupplierId | None, period: DateRange | None
    ) -> PurchaseTotals:
        found = sorted(self._filtered(supplier_id, period), key=lambda p: (p.issue_date, p.id))
        return purchase_totals(found)

    def _filtered(
        self, supplier_id: SupplierId | None, period: DateRange | None
    ) -> list[PurchaseDocument]:
        return [
            p
            for p in self._s.purchases.values()
            if p.tenant_id == self._tenant
            and (supplier_id is None or p.supplier_id == supplier_id)
            and (period is None or p.issue_date in period)
        ]

    async def delete_for_document(self, document_id: SourceDocumentId) -> None:
        if await self.get_for_document(document_id) is not None:
            del self._s.purchases[document_id]


class MemoryPurchaseQueries(_Scoped):
    async def search_suppliers(self, text: str, *, limit: int) -> tuple[SupplierMatch, ...]:
        # Aproximación sin trigramas, como ``MemorySuppliers.find_similar_by_name``.
        wanted = _key(text)
        scored = [
            (difflib.SequenceMatcher(None, _key(s.name), wanted).ratio(), s)
            for s in self._s.suppliers.values()
            if s.tenant_id == self._tenant
        ]
        ranked = sorted(
            (pair for pair in scored if wanted in _key(pair[1].name) or pair[0] >= _NAME_RATIO),
            key=lambda pair: (-pair[0], pair[1].name),
        )
        return tuple(SupplierMatch(id=s.id, name=s.name) for _, s in ranked[:limit])

    async def counted_purchases(
        self, *, period: DateRange, supplier_id: SupplierId | None, limit: int
    ) -> tuple[PurchaseSummary, ...]:
        found = [
            PurchaseSummary(
                ref=_purchase_ref(p),
                supplier_id=p.supplier_id,
                supplier_name=self._s.suppliers[p.supplier_id].name,
                base=p.base,
                tax=p.tax,
            )
            for p in self._own(supplier_id)
            if p.kind.counts_in_total and p.issue_date in period
        ]
        found.sort(key=lambda p: (p.ref.issue_date, p.id), reverse=True)
        return tuple(found[:limit])

    async def lines_by_reference(
        self, reference: str, *, supplier_id: SupplierId | None, limit: int
    ) -> tuple[PurchaseLineMatch, ...]:
        spellings = {reference, reference.upper()}
        return self._lines(lambda line: line.item_reference in spellings, supplier_id, limit)

    async def lines_by_concept(
        self, concept: str, *, supplier_id: SupplierId | None, limit: int
    ) -> tuple[PurchaseLineMatch, ...]:
        # Palabras enteras, sin las raíces del diccionario español de PostgreSQL.
        wanted = set(_key(concept).split()) - {"de", "la", "el", "del", "y"}
        return self._lines(
            lambda line: bool(wanted) and wanted <= set(_key(line.description).split()),
            supplier_id,
            limit,
        )

    def _lines(
        self, match: Callable[[PurchaseLine], bool], supplier_id: SupplierId | None, limit: int
    ) -> tuple[PurchaseLineMatch, ...]:
        found = [
            PurchaseLineMatch(
                ref=_purchase_ref(p),
                supplier_id=p.supplier_id,
                supplier_name=self._s.suppliers[p.supplier_id].name,
                approved_at=p.approved_at,
                position=position,
                line=line,
            )
            for p in self._own(supplier_id)
            for position, line in enumerate(p.lines)
            if match(line) and (line.unit_price is not None or line.amount is not None)
        ]
        found.sort(
            key=lambda m: (m.ref.issue_date, m.approved_at, m.ref.purchase_id, m.position),
            reverse=True,
        )
        return tuple(found[:limit])

    def _own(self, supplier_id: SupplierId | None) -> list[PurchaseDocument]:
        return [
            p
            for p in self._s.purchases.values()
            if p.tenant_id == self._tenant and supplier_id in {None, p.supplier_id}
        ]


def _purchase_ref(purchase: PurchaseDocument) -> PurchaseRef:
    return PurchaseRef(
        purchase_id=purchase.id,
        source_document_id=purchase.source_document_id,
        kind=purchase.kind,
        number=purchase.number,
        issue_date=purchase.issue_date,
    )


class MemoryIngestionQueue(_Scoped):
    async def enqueue(self, tenant_id: TenantId, document_id: SourceDocumentId) -> None:
        self._check(tenant_id)
        self._s.queued[len(self._s.queued)] = (tenant_id, document_id)


class MemorySearchIndex(_Scoped):
    async def lock_historical(
        self, document_id: SourceDocumentId
    ) -> HistoricalInvoiceId | HistoricalQuoteId | None:
        historical = self._s.historical.get(document_id)
        if historical is None or self._visible(historical) is None:
            return None
        self._uow.lock_log.append(f"historical-share:{historical.id}")
        return historical.id

    async def indexable_documents(
        self, customer_id: CustomerId | None = None
    ) -> tuple[SourceDocumentId, ...]:
        return tuple(
            sorted(
                (
                    h.source_document_id
                    for h in self._s.historical.values()
                    if h.tenant_id == self._tenant and customer_id in {None, h.customer_id}
                ),
                key=str,
            )
        )

    async def replace_document(
        self,
        historical_id: HistoricalInvoiceId | HistoricalQuoteId,
        chunks: Sequence[Chunk],
        *,
        vectors: Sequence[Vector] | None,
        model: EmbeddingModel | None,
    ) -> None:
        for chunk in chunks:
            self._check(chunk.tenant_id)
            assert chunk.historical_id == historical_id
        assert (vectors is None) == (model is None)
        assert vectors is None or len(vectors) == len(chunks)
        # La clave foránea: el histórico tiene que existir en la cuenta.
        if not any(
            h.id == historical_id and h.tenant_id == self._tenant
            for h in self._s.historical.values()
        ):
            raise MemoryIntegrityError("fk_chunks_historical")
        self._s.search_index[historical_id] = IndexedDocument(
            tenant_id=self._tenant,
            chunks=tuple(chunks),
            vectors=None if vectors is None else tuple(vectors),
            model=model,
        )

    async def lock_quote(self, quote_id: QuoteId) -> QuoteVersionId | None:
        quote = self._visible(self._s.quotes.get(quote_id))
        if quote is None:
            return None
        self._uow.lock_log.append(f"quote-share:{quote.id}")
        return None if quote.last_sent_version is None else quote.last_sent_version.id

    async def indexable_quotes(self, customer_id: CustomerId | None = None) -> tuple[QuoteId, ...]:
        return tuple(
            sorted(
                (
                    q.id
                    for q in self._s.quotes.values()
                    if q.tenant_id == self._tenant
                    and q.last_sent_version is not None
                    and customer_id in {None, q.customer_id}
                ),
                key=str,
            )
        )

    async def replace_quote(
        self,
        quote_id: QuoteId,
        chunks: Sequence[Chunk],
        *,
        vectors: Sequence[Vector] | None,
        model: EmbeddingModel | None,
    ) -> None:
        for chunk in chunks:
            self._check(chunk.tenant_id)
        assert len({chunk.quote_version_id for chunk in chunks}) == 1
        assert (vectors is None) == (model is None)
        assert vectors is None or len(vectors) == len(chunks)
        # La clave foránea: la versión tiene que existir en la cuenta.
        quote = self._visible(self._s.quotes.get(quote_id))
        if quote is None or chunks[0].quote_version_id not in {v.id for v in quote.versions}:
            raise MemoryIntegrityError("fk_chunks_quote_version")
        self._s.search_index[quote_id] = IndexedDocument(
            tenant_id=self._tenant,
            chunks=tuple(chunks),
            vectors=None if vectors is None else tuple(vectors),
            model=model,
        )

    async def lock_invoice(
        self, invoice_id: InvoiceId, *, replaces: Collection[InvoiceId] = ()
    ) -> bool | None:
        for locked in sorted({invoice_id, *replaces}, key=str):
            self._uow.lock_log.append(f"invoice-index:{locked}")
        invoice = self._visible(self._s.invoices.get(invoice_id))
        if invoice is None or not invoice.is_issued:
            return None
        return any(
            isinstance(other, CorrectiveInvoice)
            and other.is_issued
            and other.tenant_id == self._tenant
            and other.correction_type is CorrectionType.SUBSTITUTION
            and any(item.invoice_id == invoice_id for item in other.rectified)
            for other in self._s.invoices.values()
        )

    async def indexable_invoices(
        self, customer_id: CustomerId | None = None
    ) -> tuple[InvoiceId, ...]:
        return tuple(
            sorted(
                (
                    i.id
                    for i in self._s.invoices.values()
                    if i.tenant_id == self._tenant
                    and i.is_issued
                    and customer_id in {None, i.customer_id}
                    and (
                        i.phase_type in {BillingPhase.FULL, BillingPhase.FINAL}
                        or (
                            isinstance(i, CorrectiveInvoice)
                            and i.correction_type is CorrectionType.SUBSTITUTION
                        )
                    )
                ),
                key=str,
            )
        )

    async def replace_invoice(
        self,
        invoice_id: InvoiceId,
        chunks: Sequence[Chunk],
        *,
        vectors: Sequence[Vector] | None,
        model: EmbeddingModel | None,
        replaces: Collection[InvoiceId] = (),
    ) -> None:
        for chunk in chunks:
            self._check(chunk.tenant_id)
            assert chunk.invoice_id == invoice_id
        assert (vectors is None) == (model is None)
        assert vectors is None or len(vectors) == len(chunks)
        # Sin clave foránea (ADR-017): no se comprueba que la factura exista.
        for removed in (invoice_id, *replaces):
            indexed = self._s.search_index.get(removed)
            if indexed is not None and indexed.tenant_id == self._tenant:
                del self._s.search_index[removed]
        if chunks:
            self._s.search_index[invoice_id] = IndexedDocument(
                tenant_id=self._tenant,
                chunks=tuple(chunks),
                vectors=None if vectors is None else tuple(vectors),
                model=model,
            )


class MemoryIndexingQueue(_Scoped):
    async def enqueue(self, tenant_id: TenantId, document_id: SourceDocumentId) -> None:
        self._check(tenant_id)
        self._s.queued_indexing[len(self._s.queued_indexing)] = (tenant_id, document_id)

    async def enqueue_quote(self, tenant_id: TenantId, quote_id: QuoteId) -> None:
        self._check(tenant_id)
        queued = self._s.queued_quote_indexing
        queued[len(queued)] = (tenant_id, quote_id)

    async def enqueue_invoice(self, tenant_id: TenantId, invoice_id: InvoiceId) -> None:
        self._check(tenant_id)
        queued = self._s.queued_invoice_indexing
        queued[len(queued)] = (tenant_id, invoice_id)


class MemoryAiUsage(_Scoped):
    async def limits(self) -> AiLimits:
        return memory_limits(self._s, self._tenant)

    async def lock_account(self) -> None:
        self._uow.lock_log.append(f"ai_usage:{self._tenant}")

    async def totals_since(self, start: datetime, *, pending_since: datetime) -> AiUsageTotals:
        return _usage_totals(
            [row for row in self._s.ai_usage.values() if row.tenant_id == self._tenant],
            start,
            pending_since,
        )

    async def global_totals_since(
        self, start: datetime, *, pending_since: datetime
    ) -> AiUsageTotals:
        # Como global_ai_usage (0017): todas las cuentas, sin necesitar la fijada.
        return _usage_totals(list(self._s.ai_usage.values()), start, pending_since)

    async def add(self, entry: AiUsageEntry) -> None:
        self._check(entry.tenant_id)
        self._s.ai_usage[entry.id] = AiUsageRecord(entry)

    async def settle(
        self,
        entry_id: UUID,
        *,
        status: AiUsageStatus,
        model: str | None,
        tokens: TokenCount,
        finished_at: datetime,
    ) -> None:
        row = self._visible(self._s.ai_usage.get(entry_id))
        if row is None or row.status is not AiUsageStatus.PENDING:
            return
        self._s.ai_usage[entry_id] = replace(
            row, status=status, model=model, tokens=tokens, finished_at=finished_at
        )


def _usage_totals(
    all_rows: list["AiUsageRecord"], start: datetime, pending_since: datetime
) -> AiUsageTotals:
    rows = [row for row in all_rows if row.entry.started_at >= start]
    reserved = sum(
        row.entry.reserved_tokens
        for row in rows
        if row.status is AiUsageStatus.PENDING and row.entry.started_at >= pending_since
    )
    return AiUsageTotals(
        consumed=TokenCount(
            input_tokens=sum(row.tokens.input_tokens for row in rows),
            output_tokens=sum(row.tokens.output_tokens for row in rows),
            cache_creation_input_tokens=sum(row.tokens.cache_creation_input_tokens for row in rows),
            cache_read_input_tokens=sum(row.tokens.cache_read_input_tokens for row in rows),
        ),
        reserved=reserved,
    )


class MemoryPendingActions(_Scoped):
    """Como ``pending_actions``: la cuenta fijada hace de RLS y el contenido no cambia (KZR04)."""

    async def add(self, action: PendingAction) -> None:
        self._check(action.tenant_id)
        self._s.pending_actions[action.id] = action

    async def get(self, action_id: PendingActionId) -> PendingAction | None:
        return self._visible(self._s.pending_actions.get(action_id))

    async def count_live(self, conversation_id: ConversationId, *, at: datetime) -> int:
        return sum(
            1
            for action in self._s.pending_actions.values()
            if action.tenant_id == self._tenant
            and action.conversation_id == conversation_id
            and action.status is PendingActionStatus.PENDING
            and not action.is_expired_at(at)
        )

    async def of_conversation(self, conversation_id: ConversationId) -> tuple[ProposalRef, ...]:
        found = [
            ProposalRef(action.id, action.agent_run_id, action.created_at)
            for action in self._s.pending_actions.values()
            if action.tenant_id == self._tenant and action.conversation_id == conversation_id
        ]
        return tuple(sorted(found, key=lambda ref: (ref.created_at, ref.id)))

    async def get_for_update(self, action_id: PendingActionId) -> PendingAction | None:
        self._uow.lock_log.append(f"pending_action:{action_id}")
        return self._visible(self._s.pending_actions.get(action_id))

    async def save(self, action: PendingAction) -> None:
        self._check(action.tenant_id)
        current = self._visible(self._s.pending_actions.get(action.id))
        assert current is not None, "La propuesta no existe en la cuenta."
        assert (current.payload, current.signature, current.user_id) == (
            action.payload,
            action.signature,
            action.user_id,
        ), "KZR04: el contenido de una propuesta no cambia."
        assert action.result == current.result or (
            current.status is PendingActionStatus.CONFIRMED
            and action.status is PendingActionStatus.EXECUTED
        ), "KZR04: el resultado solo se escribe al pasar de confirmada a ejecutada."
        self._s.pending_actions[action.id] = action


class MemoryAuditEvents(_Scoped):
    """Como ``audit_events``: solo se añade (KZA01) y se lee en el orden de la real."""

    async def add(self, event: AuditEvent) -> None:
        self._check(event.tenant_id)
        if event.id in self._s.audit_events:
            msg = "PK: ya hay un evento con ese id."
            raise MemoryIntegrityError(msg)
        self._s.audit_events[event.id] = event

    async def list_for_subject(self, subject_id: UUID) -> tuple[AuditEvent, ...]:
        return tuple(
            sorted(
                (
                    e
                    for e in self._s.audit_events.values()
                    if e.tenant_id == self._tenant and e.subject_id == subject_id
                ),
                key=lambda e: (e.occurred_at, e.id),
            )
        )


class MemoryCatalog(_Scoped):
    async def add(self, item: CatalogItem) -> None:
        self._check(item.tenant_id)
        self._s.catalog[item.id] = item

    async def get(self, item_id: CatalogItemId) -> CatalogItem | None:
        return self._visible(self._s.catalog.get(item_id))

    async def save(self, item: CatalogItem) -> None:
        self._check(item.tenant_id)
        stored = self._visible(self._s.catalog.get(item.id))
        if stored is None:
            # La real hace un UPDATE que no encuentra la fila: no cambia nada.
            return
        # Como la real: el origen y la fecha de alta no se reescriben.
        self._s.catalog[item.id] = replace(item, origin=stored.origin, created_at=stored.created_at)

    async def list_items(
        self, *, archived: bool, search: str | None, limit: int
    ) -> tuple[CatalogItem, ...]:
        if limit < 1:
            msg = "Se pide al menos un concepto."
            raise ValueError(msg)
        own = [
            item
            for item in self._s.catalog.values()
            if item.tenant_id == self._tenant
            and item.is_active != archived
            and (not search or _key(search) in _key(item.concept))
        ]
        return tuple(sorted(own, key=lambda item: (item.concept.lower(), item.id))[:limit])

    async def active_with_concept(self, concept: str) -> tuple[CatalogItem, ...]:
        return tuple(
            sorted(
                (
                    item
                    for item in self._s.catalog.values()
                    if item.tenant_id == self._tenant
                    and item.is_active
                    and item.concept.lower() == concept.lower()
                ),
                key=lambda item: (item.created_at, item.id),
            )
        )

    async def dismiss_suggestion(
        self, tenant_id: TenantId, suggestion: DismissedSuggestion, *, at: datetime
    ) -> None:
        self._check(tenant_id)
        self._s.dismissed_suggestions.setdefault((tenant_id, suggestion), at)

    async def dismissed_suggestions(self, *, limit: int) -> tuple[DismissedSuggestion, ...]:
        if limit < 1:
            msg = "Se pide al menos una sugerencia."
            raise ValueError(msg)
        own = [
            (at, suggestion)
            for (tenant_id, suggestion), at in self._s.dismissed_suggestions.items()
            if tenant_id == self._tenant
        ]
        own.sort(key=lambda entry: (entry[1].concept_key, entry[1].unit or ""))
        own.sort(key=lambda entry: entry[0], reverse=True)
        return tuple(suggestion for _, suggestion in own[:limit])


# Mismo texto que SqlQuoteRepository.
_QUOTE_MODIFIED = "El presupuesto ha cambiado desde que lo abriste."


class MemoryQuotes(_Scoped):
    async def add(self, quote: Quote) -> None:
        self._check(quote.tenant_id)
        if quote.id in self._s.quotes:
            msg = "PK: ya hay un presupuesto con ese id."
            raise MemoryIntegrityError(msg)
        if any(
            q.tenant_id == quote.tenant_id and q.number == quote.number
            for q in self._s.quotes.values()
        ):
            msg = "uq_quotes_number: el número ya existe en la cuenta."
            raise MemoryIntegrityError(msg)
        customer = self._s.customers.get(quote.customer_id)
        if customer is None or customer.tenant_id != quote.tenant_id:
            msg = "FK compuesta: el cliente no existe en la cuenta del presupuesto."
            raise MemoryIntegrityError(msg)
        self._s.quotes[quote.id] = quote

    async def get(self, quote_id: QuoteId) -> Quote | None:
        return self._visible(self._s.quotes.get(quote_id))

    async def get_for_update(self, quote_id: QuoteId) -> Quote | None:
        self._uow.lock_log.append(f"quote:{quote_id}")
        return await self.get(quote_id)

    async def quote_id_of(self, version_id: QuoteVersionId) -> QuoteId | None:
        return next(
            (q.id for q in self._own() if any(v.id == version_id for v in q.versions)), None
        )

    async def get_version(self, version_id: QuoteVersionId) -> QuoteVersion | None:
        return _find_version(self._s, self._tenant, version_id)

    async def next_number(self, series: Series, year: int) -> DocumentNumber:
        self._uow.lock_log.append(f"quote_number:{series}:{year}")
        last = max(
            (
                q.number.sequence
                for q in self._own()
                if q.number.series == series and q.number.year == year
            ),
            default=0,
        )
        return DocumentNumber(series, year, last + 1)

    async def list_page(
        self,
        *,
        statuses: Collection[QuoteStatus] | None,
        search: str | None,
        after: QuoteCursor | None,
        limit: int,
    ) -> tuple[QuoteListItem, ...]:
        found = [
            q
            for q in self._searched(search)
            if (not statuses or q.status in statuses)
            and (after is None or (q.created_at, q.id) < (after.created_at, after.id))
        ]
        found.sort(key=lambda q: (q.created_at, q.id), reverse=True)
        return tuple(
            QuoteListItem(quote=q, customer_name=self._s.customers[q.customer_id].name)
            for q in found[:limit]
        )

    async def count_by_status(self, *, search: str | None) -> Mapping[QuoteStatus, int]:
        counts: dict[QuoteStatus, int] = {}
        for q in self._searched(search):
            counts[q.status] = counts.get(q.status, 0) + 1
        return counts

    async def numbers_of(self, quote_ids: Collection[QuoteId]) -> Mapping[QuoteId, DocumentNumber]:
        return {q.id: q.number for q in self._own() if q.id in quote_ids}

    async def expirable(self, today: date) -> tuple[QuoteId, ...]:
        due = [q for q in self._own() if q.is_expired_on(today)]
        return tuple(q.id for q in sorted(due, key=lambda q: (q.created_at, q.id)))

    async def save(self, quote: Quote) -> Quote:
        self._check(quote.tenant_id)
        stored = self._visible(self._s.quotes.get(quote.id))
        if stored is None or stored.lock_version != quote.lock_version:
            # La real: el UPDATE con el lock_version leído no encuentra la fila.
            raise QuoteModifiedError(_QUOTE_MODIFIED)
        if (stored.customer_id, stored.number) != (quote.customer_id, quote.number):
            raise QuoteIdentityImmutableError("KZQ01")
        sent = {v.id: v for v in stored.versions if v.is_sent}
        kept = {v.id for v in quote.versions}
        if any(version_id not in kept for version_id in sent):
            raise SentQuoteVersionImmutableError("KZQ02")
        # La real no vuelve a escribir una versión enviada: queda la guardada.
        versions = tuple(sent.get(v.id, v) for v in quote.versions)
        saved = replace(quote, versions=versions, lock_version=stored.lock_version + 1)
        self._s.quotes[quote.id] = saved
        return saved

    def _own(self) -> list[Quote]:
        return [q for q in self._s.quotes.values() if q.tenant_id == self._tenant]

    def _searched(self, search: str | None) -> list[Quote]:
        if not search:
            return self._own()
        wanted = _key(search)
        return [
            q
            for q in self._own()
            if wanted in _key(str(q.number))
            or wanted in _key(self._s.customers[q.customer_id].name)
            or wanted in _key(q.current_version.subject or "")
        ]


# Mismo texto que SqlInvoiceRepository.
_ISSUED_IS_IMMUTABLE = "Una factura emitida no se modifica; se corrige con una rectificativa."


class MemoryIntegrityError(LookupError):
    """Lo que en PostgreSQL es un ``IntegrityError`` que la unidad de trabajo no traduce.

    Claves primarias y foráneas y los triggers sin problema propio (KZF03): un
    fallo del programa, no de la persona usuaria.
    """


class MemoryInvoices(_Scoped):
    async def add_draft(self, invoice: Invoice) -> None:
        self._check(invoice.tenant_id)
        if invoice.is_issued:
            raise InvoiceAlreadyIssuedError(_ISSUED_IS_IMMUTABLE)
        if invoice.id in self._s.invoices:
            msg = "PK: ya hay una factura con ese id."
            raise MemoryIntegrityError(msg)
        customer = self._s.customers.get(invoice.customer_id)
        if customer is None or customer.tenant_id != invoice.tenant_id:
            msg = "FK compuesta: el cliente no existe en la cuenta de la factura."
            raise MemoryIntegrityError(msg)
        if (
            invoice.quote_version_id is not None
            and _find_version(self._s, invoice.tenant_id, invoice.quote_version_id) is None
        ):
            msg = "FK compuesta: la versión del presupuesto no existe en la cuenta de la factura."
            raise MemoryIntegrityError(msg)
        if isinstance(invoice, CorrectiveInvoice):
            for item in invoice.rectified:
                rectified = self._s.invoices.get(item.invoice_id)
                if rectified is None or rectified.tenant_id != invoice.tenant_id:
                    msg = "FK compuesta: la factura rectificada no existe en la cuenta."
                    raise MemoryIntegrityError(msg)
                if not rectified.is_issued:
                    msg = "KZF03: la factura rectificada no está emitida."
                    raise MemoryIntegrityError(msg)
        self._s.invoices[invoice.id] = invoice

    async def get(self, invoice_id: InvoiceId) -> Invoice | None:
        return self._visible(self._s.invoices.get(invoice_id))

    async def get_for_update(self, invoice_id: InvoiceId) -> Invoice | None:
        self._uow.lock_log.append(f"invoice:{invoice_id}")
        return await self.get(invoice_id)

    async def list_for_quote(self, quote_id: QuoteId) -> tuple[Invoice, ...]:
        quote = self._visible(self._s.quotes.get(quote_id))
        versions = set() if quote is None else {v.id for v in quote.versions}
        found = [
            i
            for i in self._s.invoices.values()
            if i.tenant_id == self._tenant and i.quote_version_id in versions
        ]
        return tuple(sorted(found, key=lambda i: (i.created_at, i.id)))

    async def list_group(self, invoice_ids: Collection[InvoiceId]) -> tuple[Invoice, ...]:
        issued = [i for i in self._s.invoices.values() if i.tenant_id == self._tenant]
        issued = [i for i in issued if i.is_issued]
        group = _linked(issued, set(invoice_ids))
        return tuple(sorted(group, key=lambda i: (i.issued_at, i.id)))

    async def corrective_draft(self, invoice_ids: Collection[InvoiceId]) -> InvoiceId | None:
        drafts = [
            i
            for i in self._s.invoices.values()
            if i.tenant_id == self._tenant
            and not i.is_issued
            and set(_rectified(i)) & set(invoice_ids)
        ]
        drafts.sort(key=lambda i: (i.created_at, i.id))
        return drafts[0].id if drafts else None

    async def last_business_withholding(self) -> Percentage | None:
        issued = [
            i
            for i in self._s.invoices.values()
            if i.tenant_id == self._tenant
            and i.is_issued
            and i.recipient_type is RecipientType.BUSINESS
            and not i.invoice_type.is_corrective
        ]
        if not issued:
            return None
        return max(issued, key=lambda i: (i.issued_at, i.id)).withholding_rate

    async def save_draft(self, invoice: Invoice) -> Invoice:
        self._check(invoice.tenant_id)
        if invoice.is_issued:
            raise InvoiceAlreadyIssuedError(_ISSUED_IS_IMMUTABLE)
        stored = self._require_stored_draft(invoice.id)
        if stored.lock_version != invoice.lock_version:
            raise InvoiceModifiedError("La factura ha cambiado desde que la abriste.")
        saved = replace(invoice, lock_version=stored.lock_version + 1)
        self._s.invoices[invoice.id] = saved
        return saved

    async def delete_draft(self, invoice_id: InvoiceId) -> None:
        self._require_stored_draft(invoice_id)
        del self._s.invoices[invoice_id]

    async def has_issued(self) -> bool:
        return any(i.tenant_id == self._tenant and i.is_issued for i in self._s.invoices.values())

    async def issued_ids(self) -> frozenset[InvoiceId]:
        return frozenset(
            i.id for i in self._s.invoices.values() if i.tenant_id == self._tenant and i.is_issued
        )

    async def mark_issued(self, invoice: Invoice) -> None:
        self._check(invoice.tenant_id)
        if not invoice.is_issued:
            msg = "mark_issued recibe la factura ya emitida por el dominio."
            raise ValueError(msg)
        stored = self._require_stored_draft(invoice.id)
        # La real solo actualiza la cabecera: las líneas y las rectificadas que
        # se guardaron con el borrador son las que quedan.
        if invoice.lines != stored.lines or _rectified(invoice) != _rectified(stored):
            msg = "mark_issued no cambia las líneas ni las rectificadas del borrador."
            raise ValueError(msg)
        self._s.invoices[invoice.id] = invoice

    def _require_stored_draft(self, invoice_id: InvoiceId) -> Invoice:
        stored = self._visible(self._s.invoices.get(invoice_id))
        if stored is None:
            raise InvoiceNotFoundError("La factura no existe.")
        if stored.is_issued:
            # Como el trigger de RN-F-02.
            raise InvoiceAlreadyIssuedError(_ISSUED_IS_IMMUTABLE)
        return stored


def _rectified(invoice: Invoice) -> tuple[InvoiceId, ...]:
    if isinstance(invoice, CorrectiveInvoice):
        return tuple(item.invoice_id for item in invoice.rectified)
    return ()


def _linked(issued: list[Invoice], found: set[InvoiceId]) -> list[Invoice]:
    """Las emitidas unidas por rectificativas a las de ``found``, incluidas."""
    while True:
        cited = [{i.id, *_rectified(i)} for i in issued]
        linked = {id_ for ids in cited if ids & found for id_ in ids}
        if linked <= found:
            return [i for i in issued if i.id in found]
        found = found | linked


class MemoryPayments(_Scoped):
    async def add(self, payment: Payment) -> None:
        self._check(payment.tenant_id)
        self._s.payments[payment.id] = payment

    async def void(self, payment_id: PaymentId, user_id: UserId, at: datetime) -> None:
        payment = self._visible(self._s.payments.get(payment_id))
        if payment is None or payment.is_voided:
            msg = "FK o PK: el movimiento no es de la cuenta o ya está anulado."
            raise MemoryIntegrityError(msg)
        self._s.payments[payment_id] = replace(payment, voided_at=at)
        self._s.payment_voided_by[payment_id] = user_id

    async def list_for(self, invoice_ids: Collection[InvoiceId]) -> tuple[Payment, ...]:
        # El orden de SqlPaymentRepository: fecha de cobro, fecha de registro e id.
        return tuple(
            sorted(
                (
                    p
                    for p in self._s.payments.values()
                    if p.tenant_id == self._tenant and p.invoice_id in invoice_ids
                ),
                key=lambda p: (p.paid_at, p.created_at, p.id),
            )
        )


class MemoryInvoiceBook(_Scoped):
    async def entries(self, period: DateRange, *, limit: int) -> tuple[InvoiceBookEntry, ...]:
        found = [
            i
            for i in self._s.invoices.values()
            if i.tenant_id == self._tenant and i.issue_date is not None and i.issue_date in period
        ]
        found.sort(key=lambda i: (i.issue_date, i.series.code, i.number and i.number.sequence))
        return tuple(self._entry(invoice) for invoice in found[:limit])

    def _entry(self, invoice: Invoice) -> InvoiceBookEntry:
        assert invoice.number is not None
        assert invoice.issue_date is not None
        assert invoice.recipient is not None
        corrective = invoice if isinstance(invoice, CorrectiveInvoice) else None
        rectified = None if corrective is None else corrective.rectified_totals
        return InvoiceBookEntry(
            number=invoice.number,
            issue_date=invoice.issue_date,
            operation_date=invoice.operation_date,
            invoice_type=invoice.invoice_type,
            customer_tax_id=invoice.recipient.tax_id.value,
            customer_name=invoice.recipient.name,
            description=invoice.description or "",
            base=invoice.totals.base,
            tax_rate=invoice.treatment.rate,
            tax=invoice.totals.tax,
            withholding_rate=invoice.withholding_rate,
            withholding=invoice.totals.withholding,
            total=invoice.totals.total_amount,
            rectifies=() if corrective is None else tuple(r.number for r in corrective.rectified),
            correction_type=None if corrective is None else corrective.correction_type,
            rectified=rectified,
            rectified_withholding=(
                None
                if rectified is None
                else sum_money(
                    self._s.invoices[cited].totals.withholding for cited in _rectified(invoice)
                )
            ),
        )


class MemoryReceivables(_Scoped):
    """Con las reglas del dominio; el SQL de verdad se compara con ellas en PostgreSQL."""

    async def page(
        self,
        *,
        wanted: InvoiceFilter,
        search: str | None,
        after: InvoiceCursor | None,
        limit: int,
        today: date,
    ) -> tuple[InvoiceListItem, ...]:
        items = [i for i in self._items(search, today) if _matches(i, wanted)]
        items.sort(key=lambda i: _position(i.cursor))
        if after is not None:
            items = [i for i in items if _position(i.cursor) > _position(after)]
        return tuple(items[:limit])

    async def counts(self, *, search: str | None, today: date) -> Mapping[InvoiceFilter, int]:
        items = self._items(search, today)
        return {wanted: sum(_matches(i, wanted) for i in items) for wanted in InvoiceFilter}

    async def overdue(self, *, today: date) -> OverdueSummary:
        late = [i.balance for i in self._items(None, today) if _matches(i, InvoiceFilter.OVERDUE)]
        return OverdueSummary(
            count=len(late), amount=sum_money(b.overdue for b in late if b is not None)
        )

    def _items(self, search: str | None, today: date) -> list[InvoiceListItem]:
        wanted = None if search is None else _key(search)
        items = [
            self._item(invoice, today)
            for invoice in self._s.invoices.values()
            if invoice.tenant_id == self._tenant
        ]
        return [
            i
            for i in items
            if wanted is None
            or wanted in _key(i.customer_name)
            or wanted in _key(str(i.number or ""))
        ]

    def _item(self, invoice: Invoice, today: date) -> InvoiceListItem:
        customer = self._s.customers[invoice.customer_id]
        group = self._group(invoice)
        substitute = substitutions(group).get(invoice.id)
        balance, carrier = None, None
        if invoice.is_issued and substitute is None:
            ids = {i.id for i in group}
            payments = [p for p in self._s.payments.values() if p.invoice_id in ids]
            balance = invoice_balance(group, payments, today)
            carrier = standing_invoices(group)[0].id
        return InvoiceListItem(
            id=invoice.id,
            status=invoice.status,
            is_corrective=isinstance(invoice, CorrectiveInvoice),
            phase=invoice.phase_type,
            number=invoice.number,
            customer_id=invoice.customer_id,
            customer_name=customer.name if invoice.recipient is None else invoice.recipient.name,
            description=invoice.description,
            issue_date=invoice.issue_date,
            due_date=invoice.due_date,
            total=None if _vat_is_pending(invoice) else invoice.totals.total_amount,
            balance=balance,
            balance_of=None if carrier == invoice.id else self._reference(carrier),
            substituted_by=self._reference(substitute),
            rectified=any(
                i.is_issued
                and isinstance(i, CorrectiveInvoice)
                and i.correction_type is CorrectionType.DIFFERENCE
                and invoice.id in _rectified(i)
                for i in group
            ),
            sorted_at=invoice.issued_at or invoice.created_at,
        )

    def _group(self, invoice: Invoice) -> list[Invoice]:
        issued = [i for i in self._s.invoices.values() if i.tenant_id == self._tenant]
        return _linked([i for i in issued if i.is_issued], {invoice.id})

    def _reference(self, invoice_id: InvoiceId | None) -> InvoiceReference | None:
        invoice = None if invoice_id is None else self._s.invoices[invoice_id]
        if invoice is None or invoice.number is None:
            return None
        return InvoiceReference(invoice.id, invoice.number)


def _position(cursor: InvoiceCursor) -> tuple[bool, float, int]:
    return (cursor.status is InvoiceStatus.ISSUED, -cursor.at.timestamp(), -cursor.id.int)


def _matches(item: InvoiceListItem, wanted: InvoiceFilter) -> bool:
    if wanted is InvoiceFilter.ALL:
        return True
    if wanted is InvoiceFilter.DRAFT:
        return item.status is InvoiceStatus.DRAFT
    balance = item.balance
    if balance is None or not item.carries_balance:
        return False
    return {
        InvoiceFilter.UNPAID: balance.pending.is_positive(),
        InvoiceFilter.OVERDUE: balance.is_overdue,
        InvoiceFilter.PAID: balance.status is PaymentStatus.PAID,
        InvoiceFilter.REFUND_DUE: balance.pending.is_negative(),
    }[wanted]


def _vat_is_pending(invoice: Invoice) -> bool:
    if invoice.is_issued or invoice.quote_version_id is not None:
        return False
    return not is_outside_only(invoice.lines) and (
        works_decision(invoice.lines, invoice.recipient_type, invoice.dwelling_over_two_years)
        is None
    )


class MemorySeriesCounters(_Scoped):
    async def lock(self, series: Series, year: int) -> SeriesCounter:
        self._uow.lock_log.append(f"series_counter:{series}:{year}")
        key = (self._tenant, series.code, year)
        return self._s.counters.setdefault(key, SeriesCounter(series, year, None, None))

    async def get(self, series: Series, year: int) -> SeriesCounter:
        stored = self._s.counters.get((self._tenant, series.code, year))
        return stored or SeriesCounter(series, year, None, None)

    async def last_issue_date(self, series: Series) -> date | None:
        dates = [
            counter.last_issue_date
            for (tenant_id, code, _), counter in self._s.counters.items()
            if tenant_id == self._tenant
            and code == series.code
            and counter.last_issue_date is not None
        ]
        return max(dates, default=None)

    async def save(self, counter: SeriesCounter) -> None:
        self._s.counters[(self._tenant, counter.series.code, counter.year)] = counter


class MemoryBillingChain(_Scoped):
    def __init__(self, state: MemoryState, uow: "MemoryUnitOfWork") -> None:
        super().__init__(state, uow)
        self._locked = False

    async def lock_head(self) -> BillingRecord | None:
        self._uow.lock_log.append("chain_head")
        head = self._s.chain_heads.setdefault(self._tenant, None)
        self._locked = True
        return None if head is None else self._s.billing_records[head]

    async def append(self, record: BillingRecord) -> None:
        self._check(record.tenant_id)
        if not self._locked:
            msg = "Hay que bloquear la cabeza de la cadena antes de añadir un registro."
            raise RuntimeError(msg)
        head = self._s.chain_heads[self._tenant]
        expected = None if head is None else self._s.billing_records[head].as_link()
        if record.previous != expected:
            # Como el trigger de enlace y el UNIQUE de previous_record_id.
            msg = "RN-F-07: el registro no sigue al último de la cadena."
            raise ValueError(msg)
        self._s.billing_records[record.id] = record
        self._s.previous_records[record.id] = head
        self._s.chain_heads[self._tenant] = record.id

    async def list_chain(self) -> tuple[BillingRecord, ...]:
        chain: list[BillingRecord] = []
        current = self._s.chain_heads.get(self._tenant)
        while current is not None:
            chain.append(self._s.billing_records[current])
            current = self._s.previous_records[current]
        return tuple(reversed(chain))

    async def stored(self) -> StoredChain:
        return StoredChain(
            head=self._s.chain_heads.get(self._tenant),
            records=tuple(
                StoredRecord.of(record, self._s.previous_records[record.id])
                for record in self._s.billing_records.values()
                if record.tenant_id == self._tenant
            ),
        )


class MemoryTranscriptions(_Scoped):
    """Como ``SqlTranscriptionRepository``: la cuenta fijada hace de RLS y el índice
    parcial ``uq_transcriptions_active_user`` se comprueba al añadir."""

    def _mine(self) -> list[Transcription]:
        return [t for t in self._s.transcriptions.values() if t.tenant_id == self._tenant]

    async def add(self, transcription: Transcription) -> None:
        self._check(transcription.tenant_id)
        if any(t.user_id == transcription.user_id and t.is_active for t in self._mine()):
            msg = "Ya hay una transcripción en curso."
            raise TranscriptionInProgressError(msg)
        self._s.transcriptions[transcription.id] = transcription

    async def get_for_update(self, transcription_id: TranscriptionId) -> Transcription | None:
        self._uow.lock_log.append(f"transcription:{transcription_id}")
        return self._visible(self._s.transcriptions.get(transcription_id))

    async def save(self, transcription: Transcription) -> None:
        self._check(transcription.tenant_id)
        if self._visible(self._s.transcriptions.get(transcription.id)) is not None:
            self._s.transcriptions[transcription.id] = transcription

    async def get_for_run(self, transcription_id: TranscriptionId) -> Transcription | None:
        # Como el SQL: sin el texto, que el rol del worker de la voz no puede leer.
        self._uow.lock_log.append(f"transcription:{transcription_id}")
        found = self._visible(self._s.transcriptions.get(transcription_id))
        return None if found is None else replace(found, text=None)

    async def save_run(self, transcription: Transcription) -> None:
        self._check(transcription.tenant_id)
        current = self._visible(self._s.transcriptions.get(transcription.id))
        if current is not None and current.is_active:
            self._s.transcriptions[transcription.id] = replace(
                transcription, delivered_at=current.delivered_at
            )

    async def active_for_user(self, user_id: UserId) -> tuple[Transcription, ...]:
        return tuple(t for t in self._mine() if t.user_id == user_id and t.is_active)

    async def lock_daily_quota(self, account_id: TenantId) -> None:
        self._uow.lock_log.append(f"voice_quota:{account_id}")

    async def audio_ms_since(self, since: datetime) -> int:
        return sum(t.duration_ms for t in self._mine() if t.created_at >= since)

    async def fail_active_created_before(self, cutoff: datetime, at: datetime) -> int:
        stale = [t for t in self._mine() if t.is_active and t.created_at <= cutoff]
        for transcription in stale:
            self._s.transcriptions[transcription.id] = transcription.fail(
                TranscriptionFailure.FAILED, at
            )
        return len(stale)

    async def clear_text_created_before(self, cutoff: datetime) -> int:
        with_text = [t for t in self._mine() if t.text is not None and t.created_at <= cutoff]
        for transcription in with_text:
            self._s.transcriptions[transcription.id] = replace(transcription, text=None)
        return len(with_text)

    async def delete_created_before(self, cutoff: datetime) -> int:
        old = [t for t in self._mine() if t.created_at < cutoff]
        for transcription in old:
            del self._s.transcriptions[transcription.id]
        return len(old)


class MemoryTranscriptionQueue(_Scoped):
    async def enqueue(self, tenant_id: TenantId, transcription_id: TranscriptionId) -> None:
        self._check(tenant_id)
        queued = self._s.queued_transcriptions
        queued[len(queued)] = (tenant_id, transcription_id)


class MemoryUnitOfWork:
    def __init__(self, store: "MemoryUnitOfWorkFactory") -> None:
        self._store = store
        self._working = store.state.copy()
        self.tenant_id: TenantId | None = None
        self.lock_log = store.lock_log
        self._accounts = MemoryAccounts(self._working, self)
        self._auth_throttles = MemoryAuthThrottles(self._working)
        self._account_emails = MemoryAccountEmails(self._working)
        self._platform = MemoryPlatform(self._working)
        self._professional = MemoryProfessional(self._working, self)
        self._customers = MemoryCustomers(self._working, self)
        self._catalog = MemoryCatalog(self._working, self)
        self._quotes = MemoryQuotes(self._working, self)
        self._invoices = MemoryInvoices(self._working, self)
        self._payments = MemoryPayments(self._working, self)
        self._receivables = MemoryReceivables(self._working, self)
        self._invoice_book = MemoryInvoiceBook(self._working, self)
        self._series_counters = MemorySeriesCounters(self._working, self)
        self._billing_chain = MemoryBillingChain(self._working, self)
        self._documents = MemoryDocuments(self._working, self)
        self._historical = MemoryHistorical(self._working, self)
        self._suppliers = MemorySuppliers(self._working, self)
        self._purchases = MemoryPurchases(self._working, self)
        self._purchase_queries = MemoryPurchaseQueries(self._working, self)
        self._ingestion_queue = MemoryIngestionQueue(self._working, self)
        self._search_index = MemorySearchIndex(self._working, self)
        self._indexing_queue = MemoryIndexingQueue(self._working, self)
        self._ai_usage = MemoryAiUsage(self._working, self)
        self._pending_actions = MemoryPendingActions(self._working, self)
        self._audit_events = MemoryAuditEvents(self._working, self)
        self._transcriptions = MemoryTranscriptions(self._working, self)
        self._transcription_queue = MemoryTranscriptionQueue(self._working, self)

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
    def receivables(self) -> Receivables:
        return self._receivables

    @property
    def invoice_book(self) -> InvoiceBookReader:
        return self._invoice_book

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

    @property
    def conversation_retention(self) -> ConversationRetention:
        # Guionizado en la fábrica: el borrado de verdad se prueba contra PostgreSQL.
        self._store.conversation_retention.bind(self.tenant_id)
        return self._store.conversation_retention

    @property
    def billing_queries(self) -> BillingQueries:
        # Guionizado en la fábrica: las consultas agregadas se prueban contra PostgreSQL.
        self._store.billing_queries.bind(self.tenant_id)
        return self._store.billing_queries

    async def set_tenant(self, tenant_id: TenantId) -> None:
        self.tenant_id = tenant_id

    async def commit(self) -> None:
        self._store.state = self._working.copy()


class MemoryUnitOfWorkFactory:
    def __init__(self) -> None:
        self.state = MemoryState()
        # Orden de los bloqueos pedidos por todas las unidades de trabajo.
        self.lock_log: list[str] = []
        self.billing_queries = ScriptedBillingQueries()
        self.conversation_retention = ScriptedConversationRetention()

    def set_platform(self, **changes: Any) -> None:
        """Cambia ajustes de la plataforma sin pasar por la zona ni dejar registro."""
        self.state.platform_settings[1] = replace(self.state.platform_settings[1], **changes)

    @asynccontextmanager
    async def __call__(self) -> AsyncIterator[PurchaseUnitOfWork]:
        yield MemoryUnitOfWork(self)
