"""Casos de uso ya compuestos que la API recibe de bootstrap.py."""

from dataclasses import dataclass

from kapataz.application.ai_usage.monthly_usage import MonthlyUsageReader
from kapataz.application.use_cases.accept_ai_notice import AcceptAiNotice
from kapataz.application.use_cases.account_space import GetSpaceStatus, SwitchAccountSpace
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
from kapataz.application.use_cases.documents.watch_document_progress import (
    WatchDocumentProgress,
)
from kapataz.application.use_cases.empty_demo_space import EmptyDemoSpace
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
from kapataz.application.use_cases.pending_actions.discard_pending_action import (
    DiscardPendingAction,
)
from kapataz.application.use_cases.pending_actions.get_pending_action import GetPendingAction
from kapataz.application.use_cases.platform.access import (
    AuthenticatePlatformSession,
    ClosePlatformSession,
    OpenPlatformSession,
)
from kapataz.application.use_cases.platform.administer_from_zone import AdministerFromZone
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
from kapataz.application.use_cases.queries.usual_price import GetUsualPrice
from kapataz.application.use_cases.quotes.accept_quote import AcceptQuote
from kapataz.application.use_cases.quotes.create_quote_draft import CreateQuoteDraft
from kapataz.application.use_cases.quotes.discard_quote_version import DiscardQuoteVersion
from kapataz.application.use_cases.quotes.duplicate_quote import DuplicateQuote
from kapataz.application.use_cases.quotes.get_quote import GetQuote
from kapataz.application.use_cases.quotes.get_quote_version import GetQuoteVersion
from kapataz.application.use_cases.quotes.list_quotes_page import ListQuotesPage
from kapataz.application.use_cases.quotes.quote_pdf import GetQuoteSendSummary, RenderQuotePdf
from kapataz.application.use_cases.quotes.reject_quote import RejectQuote
from kapataz.application.use_cases.quotes.revise_quote import ReviseQuote
from kapataz.application.use_cases.quotes.send_quote import SendQuote
from kapataz.application.use_cases.quotes.update_quote_draft import UpdateQuoteDraft
from kapataz.application.use_cases.register_account import RegisterAccount
from kapataz.application.use_cases.second_factor import (
    ChangeSecondFactor,
    GetSecondFactorStatus,
    PrepareSecondFactor,
)
from kapataz.application.use_cases.set_up_demo_space import SetUpDemoSpace
from kapataz.application.use_cases.speech.cancel_transcription import CancelTranscription
from kapataz.application.use_cases.speech.get_transcription import GetTranscription
from kapataz.application.use_cases.speech.start_transcription import StartTranscription
from kapataz.application.use_cases.stream_chat_reply import StreamChatReply
from kapataz.application.use_cases.support_contact import SupportContact
from kapataz.application.use_cases.verify_email import VerifyEmail
from kapataz.domain.clock import Clock


@dataclass(frozen=True, slots=True)
class PlatformServices:
    """La zona de superadministración (ADR-031). Van aparte: solo los usa su aplicación."""

    open_session: OpenPlatformSession
    authenticate_session: AuthenticatePlatformSession
    close_session: ClosePlatformSession
    administer: AdministerFromZone
    view: ViewPlatform


@dataclass(frozen=True, slots=True)
class AppServices:
    clock: Clock
    platform: PlatformServices
    register_account: RegisterAccount
    support_contact: SupportContact
    verify_email: VerifyEmail
    request_password_reset: RequestPasswordReset
    reset_password: ResetPassword
    change_password: ChangePassword
    log_in: LogIn
    complete_login: CompleteLogin
    log_out: LogOut
    authenticate_session: AuthenticateSession
    list_open_sessions: ListOpenSessions
    close_session: CloseSession
    close_other_sessions: CloseOtherSessions
    get_second_factor_status: GetSecondFactorStatus
    prepare_second_factor: PrepareSecondFactor
    change_second_factor: ChangeSecondFactor
    switch_account_space: SwitchAccountSpace
    get_space_status: GetSpaceStatus
    set_up_demo_space: SetUpDemoSpace
    empty_demo_space: EmptyDemoSpace
    accept_ai_notice: AcceptAiNotice
    monthly_usage: MonthlyUsageReader
    stream_chat_reply: StreamChatReply
    list_conversations: ListConversations
    get_conversation: GetConversation
    delete_conversation: DeleteConversation
    check_health: CheckHealth
    import_documents: ImportDocuments
    import_photos: ImportPhotos
    check_photo_notice: CheckPhotoNotice
    list_documents: ListDocuments
    get_document: GetDocument
    get_document_file: GetDocumentFile
    correct_extraction: CorrectExtraction
    approve_document: ApproveDocument
    exclude_document: ExcludeDocument
    delete_document: DeleteDocument
    reopen_document: ReopenDocument
    retry_document: RetryDocument
    reclassify_document: ReclassifyDocument
    propose_customers: ProposeCustomers
    propose_suppliers: ProposeSuppliers
    watch_document_progress: WatchDocumentProgress
    confirm_pending_action: ConfirmPendingAction
    discard_pending_action: DiscardPendingAction
    get_pending_action: GetPendingAction
    # Presupuestos (Bloque 7).
    list_quotes: ListQuotesPage
    get_quote: GetQuote
    get_quote_version: GetQuoteVersion
    render_quote_pdf: RenderQuotePdf
    get_quote_send_summary: GetQuoteSendSummary
    create_quote_draft: CreateQuoteDraft
    update_quote_draft: UpdateQuoteDraft
    revise_quote: ReviseQuote
    send_quote: SendQuote
    accept_quote: AcceptQuote
    reject_quote: RejectQuote
    discard_quote_version: DiscardQuoteVersion
    duplicate_quote: DuplicateQuote
    get_usual_price: GetUsualPrice
    propose_quote_lines: ProposeQuoteLines
    list_catalog_items: ListCatalogItems
    create_catalog_item: CreateCatalogItem
    update_catalog_item: UpdateCatalogItem
    archive_catalog_item: ArchiveCatalogItem
    restore_catalog_item: RestoreCatalogItem
    list_catalog_suggestions: ListCatalogSuggestions
    accept_catalog_suggestion: AcceptCatalogSuggestion
    dismiss_catalog_suggestion: DismissCatalogSuggestion
    search_customers: SearchCustomers
    list_purchases: ListPurchases
    search_suppliers: SearchSuppliers
    get_supplier: GetSupplier
    update_supplier: UpdateSupplier
    merge_suppliers: MergeSuppliers
    delete_supplier: DeleteSupplier
    create_customer: CreateCustomer
    # Mis datos y edición de clientes (Bloque 8).
    get_customer: GetCustomer
    update_customer: UpdateCustomer
    get_professional: GetProfessional
    save_professional: SaveProfessional
    # Facturas (Bloque 8).
    create_invoice_draft: CreateInvoiceDraft
    invoice_quote: InvoiceQuote
    get_quote_billing: GetQuoteBilling
    close_quote_billing: CloseQuoteBilling
    get_invoice: GetInvoice
    update_invoice_draft: UpdateInvoiceDraft
    delete_invoice_draft: DeleteInvoiceDraft
    get_issue_summary: GetIssueSummary
    issue_invoice: IssueInvoice
    list_invoices: ListInvoicesPage
    render_invoice_pdf: RenderInvoicePdf
    get_invoice_book: GetInvoiceBook
    export_invoice_book: ExportInvoiceBook
    get_overdue_summary: GetOverdueSummary
    register_movement: RegisterMovement
    void_movement: VoidMovement
    get_claim: GetClaim
    get_invoice_history: GetInvoiceHistory
    get_correction_options: GetCorrectionOptions
    create_correction: CreateCorrection
    correct_overbilling: CorrectOverbilling
    update_corrective_draft: UpdateCorrectiveDraft
    # Voz (Bloque 9, ADR-011).
    start_transcription: StartTranscription
    get_transcription: GetTranscription
    cancel_transcription: CancelTranscription
