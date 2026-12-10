"""Casos de uso ya compuestos que la API recibe de bootstrap.py."""

from dataclasses import dataclass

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
from kapataz.application.use_cases.log_in import LogIn
from kapataz.application.use_cases.log_out import LogOut
from kapataz.application.use_cases.pending_actions.confirm_pending_action import (
    ConfirmPendingAction,
)
from kapataz.application.use_cases.pending_actions.discard_pending_action import (
    DiscardPendingAction,
)
from kapataz.application.use_cases.register_account import RegisterAccount
from kapataz.application.use_cases.stream_chat_reply import StreamChatReply
from kapataz.application.use_cases.verify_email import VerifyEmail
from kapataz.domain.clock import Clock


@dataclass(frozen=True, slots=True)
class AppServices:
    clock: Clock
    register_account: RegisterAccount
    verify_email: VerifyEmail
    log_in: LogIn
    log_out: LogOut
    authenticate_session: AuthenticateSession
    stream_chat_reply: StreamChatReply
    check_health: CheckHealth
    import_documents: ImportDocuments
    list_documents: ListDocuments
    get_document: GetDocument
    get_document_file: GetDocumentFile
    correct_extraction: CorrectExtraction
    approve_document: ApproveDocument
    exclude_document: ExcludeDocument
    reopen_document: ReopenDocument
    retry_document: RetryDocument
    reclassify_document: ReclassifyDocument
    propose_customers: ProposeCustomers
    watch_document_progress: WatchDocumentProgress
    confirm_pending_action: ConfirmPendingAction
    discard_pending_action: DiscardPendingAction
