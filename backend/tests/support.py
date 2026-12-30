"""Utilidades compartidas: configuración de prueba y app con adaptadores falsos."""

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from random import randrange
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kapataz.api.app import create_app
from kapataz.api.cookies import AuthCookies
from kapataz.api.csrf import CSRF_HEADER
from kapataz.api.dependencies import SPACE_HEADER
from kapataz.application.agent.action_executors import PendingActionExecutors
from kapataz.application.agent.llm_binding import LlmBinder, UnmeteredBinder
from kapataz.application.ai_usage.chat_admission import ChatAdmission
from kapataz.application.ports.agent import AgentStore
from kapataz.application.ports.document_changes import DocumentChangeFeed
from kapataz.application.ports.email import AccountEmailKind, EmailPort
from kapataz.application.ports.file_storage import FileStoragePort
from kapataz.application.ports.fiscal import BillingRecordSubmissionPort
from kapataz.application.ports.persistence import DatabaseProbe
from kapataz.application.ports.pseudonymizer import PseudonymizerPort
from kapataz.application.ports.purchases import PurchaseUnitOfWorkFactory
from kapataz.application.ports.security import PasswordHasher
from kapataz.application.ports.speech import AudioStore
from kapataz.application.use_cases.account_links import AccountLinkBuilder
from kapataz.application.use_cases.send_account_email import SendAccountEmail
from kapataz.bootstrap import build_services
from kapataz.domain.accounts.ai_notice import AI_NOTICE_VERSION
from kapataz.domain.accounts.throttling import AuthLimits
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.fiscal.null_submission import NullBillingRecordSubmission
from kapataz.infrastructure.llm.fake_llm import FakeLlm
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from kapataz.infrastructure.security.argon2_hasher import Argon2PasswordHasher
from kapataz.infrastructure.settings import Settings
from tests.fakes.agent_store import InMemoryAgentStore
from tests.fakes.audio_store import MemoryAudioStore
from tests.fakes.document_changes import MemoryDocumentChangeFeed
from tests.fakes.email_jobs import EmailJobs
from tests.fakes.file_storage import MemoryFileStorage
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.fakes.recording import RecordingEmail, RecordingLlm, SentEmail
from tests.fakes.suspicious_sources import InMemorySuspiciousSources

TEST_SECRET_KEY = "clave-de-pruebas-que-no-es-secreta-0123456789"  # gitleaks:allow (solo pruebas)
TEST_PENDING_ACTION_SECRET = "firma-de-propuestas-de-pruebas-0123456789"  # gitleaks:allow
TEST_SECOND_FACTOR_KEY = "cifrado-del-segundo-factor-de-pruebas-0123456789"  # gitleaks:allow
STRONG_PASSWORD = "caballo-grapa-bateria-correcta"
NO_STATIC_DIR = Path(__file__).parent / "_sin_build_de_vue"
START = datetime(2026, 11, 12, 9, 0, tzinfo=UTC)


# Los PDF de los datos de ejemplo, donde los tiene el repositorio.
DEMO_FILES_DIR = Path(__file__).resolve().parents[2] / "samples"


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "app_env": "local",
        "database_url": "postgresql://kapataz_app:x@localhost:5432/kapataz",
        "secret_key": TEST_SECRET_KEY,
        "pending_action_secret": TEST_PENDING_ACTION_SECRET,
        "second_factor_key": TEST_SECOND_FACTOR_KEY,
        "public_base_url": "https://kapataz.test",
        "llm_backend": "fake",
        "email_backend": "fake",
        "cookie_secure": True,
        "git_commit": "abc1234",
        "demo_files_dir": DEMO_FILES_DIR,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def fast_hasher() -> Argon2PasswordHasher:
    """Argon2id con coste mínimo: mismo algoritmo, pruebas rápidas."""
    return Argon2PasswordHasher(time_cost=1, memory_cost_kib=64)


class StubDatabaseProbe:
    def __init__(self, *, ok: bool = True, error: Exception | None = None) -> None:
        self.ok = ok
        self.error = error

    async def ping(self) -> bool:
        if self.error is not None:
            raise self.error
        return self.ok


@dataclass
class Harness:
    client: TestClient
    settings: Settings
    email: RecordingEmail
    llm: FakeLlm
    clock: FrozenClock
    uow_factory: PurchaseUnitOfWorkFactory
    storage: FileStoragePort
    document_changes: DocumentChangeFeed
    subscriptions: FakeSubscriptions
    agent_store: AgentStore
    # Los emails encolados, y quien los envía: hace de worker.
    email_jobs: EmailJobs
    send_email: SendAccountEmail
    # El espacio que la pestaña cree tener (docs/08 §6.2). None: no manda la cabecera.
    space: str | None = None
    # El tmpfs del audio dictado (D3), en memoria.
    audio_store: AudioStore = field(default_factory=MemoryAudioStore)

    @property
    def app(self) -> FastAPI:
        """La app de FastAPI que hay detrás del cliente."""
        app = self.client.app
        assert isinstance(app, FastAPI)
        return app

    @property
    def memory_uow(self) -> MemoryUnitOfWorkFactory:
        """La unidad de trabajo en memoria, para mirar su estado (no vale con PostgreSQL)."""
        assert isinstance(self.uow_factory, MemoryUnitOfWorkFactory)
        return self.uow_factory

    @property
    def memory_storage(self) -> MemoryFileStorage:
        assert isinstance(self.storage, MemoryFileStorage)
        return self.storage

    @property
    def memory_changes(self) -> MemoryDocumentChangeFeed:
        assert isinstance(self.document_changes, MemoryDocumentChangeFeed)
        return self.document_changes

    @property
    def cookies(self) -> AuthCookies:
        """Nombres de las cookies con esta configuración (``__Host-`` con ``cookie_secure``)."""
        return AuthCookies(secure=self.settings.cookie_secure)

    def csrf_token(self) -> str:
        token = self.client.cookies.get(self.cookies.csrf_name)
        if token is None:
            response = self.client.get("/api/auth/csrf")
            assert response.status_code == 204
            token = self.client.cookies.get(self.cookies.csrf_name)
        assert token is not None
        return token

    def write_headers(self) -> dict[str, str]:
        headers = {CSRF_HEADER: self.csrf_token()}
        if self.space is not None:
            headers[SPACE_HEADER] = self.space
        return headers

    def post(self, path: str, json: dict[str, Any] | None = None) -> httpx2.Response:
        return self.client.post(path, json=json, headers=self.write_headers())

    def put(self, path: str, json: dict[str, Any]) -> httpx2.Response:
        return self.client.put(path, json=json, headers=self.write_headers())

    def delete(self, path: str) -> httpx2.Response:
        return self.client.delete(path, headers=self.write_headers())

    def upload(self, *files: tuple[str, bytes]) -> httpx2.Response:
        """Sube PDF a /api/documents como lo hace el navegador (multipart, campo files)."""
        return self.client.post(
            "/api/documents",
            files=[("files", (name, content, "application/pdf")) for name, content in files],
            headers=self.write_headers(),
        )

    def deliver_emails(self) -> list[SentEmail]:
        """Lo que hace el worker con lo encolado. Devuelve los emails que han salido ahora."""
        assert self.client.portal is not None
        before = len(self.email.sent)
        for kind, reference in self.client.portal.call(self.email_jobs.take):
            self.client.portal.call(self.send_email.execute, kind, reference)
        return self.email.sent[before:]

    def _last_token(self, kind: AccountEmailKind) -> str:
        self.deliver_emails()
        url = [sent.url for sent in self.email.sent if sent.kind is kind][-1]
        return parse_qs(urlsplit(url).query)["token"][0]

    def last_verification_token(self) -> str:
        return self._last_token(AccountEmailKind.VERIFICATION)

    def last_reset_token(self) -> str:
        return self._last_token(AccountEmailKind.PASSWORD_RESET)

    def verify_email(self, token: str, password: str = STRONG_PASSWORD) -> httpx2.Response:
        return self.post("/api/auth/verify-email", {"token": token, "password": password})

    def register_and_verify(self, email: str, password: str = STRONG_PASSWORD) -> None:
        response = self.post("/api/auth/register", {"email": email, "password": password})
        assert response.status_code == 202, response.text
        response = self.verify_email(self.last_verification_token(), password)
        assert response.status_code == 204, response.text

    def log_in(
        self, email: str, password: str = STRONG_PASSWORD, *, ai_notice: bool = True
    ) -> httpx2.Response:
        """Entra y, salvo que la prueba diga otra cosa, acepta el aviso de IA (RNF-01)."""
        response = self.post("/api/auth/login", {"email": email, "password": password})
        if ai_notice and response.status_code == 204:
            # Cada sesión empieza en la cuenta propia: sin cabecera de espacio.
            accepted = self.client.put(
                "/api/auth/ai-notice",
                json={"version": AI_NOTICE_VERSION},
                headers={CSRF_HEADER: self.csrf_token()},
            )
            assert accepted.status_code == 200, accepted.text
        return response


@contextmanager
def harness(
    settings: Settings | None = None,
    *,
    llm: FakeLlm | None = None,
    subscriptions: FakeSubscriptions | None = None,
    database_probe: DatabaseProbe | None = None,
    uow_factory: PurchaseUnitOfWorkFactory | None = None,
    email_port: EmailPort | None = None,
    static_dir: Path = NO_STATIC_DIR,
    base_url: str = "https://testserver",
    storage: FileStoragePort | None = None,
    document_changes: DocumentChangeFeed | None = None,
    on_shutdown: Callable[[], Awaitable[None]] | None = None,
    hasher: PasswordHasher | None = None,
    pseudonymizer: PseudonymizerPort | None = None,
    agent_store: AgentStore | None = None,
    action_executors: PendingActionExecutors | None = None,
    llm_binder: LlmBinder | None = None,
    chat_admission: ChatAdmission | None = None,
    audio_store: AudioStore | None = None,
    auth_limits: AuthLimits | None = None,
    client_ip: str | None = None,
    billing_submission: BillingRecordSubmissionPort | None = None,
) -> Iterator[Harness]:
    resolved = settings or make_settings()
    clock = FrozenClock(START)
    email = RecordingEmail()
    fake_llm = llm or RecordingLlm()
    factory = uow_factory or MemoryUnitOfWorkFactory()
    file_storage = storage or MemoryFileStorage()
    changes = document_changes or MemoryDocumentChangeFeed()
    fake_subscriptions = subscriptions or FakeSubscriptions()
    store = agent_store or InMemoryAgentStore()
    audio = audio_store or MemoryAudioStore()
    services = build_services(
        resolved,
        uow_factory=factory,
        database_probe=database_probe or StubDatabaseProbe(),
        clock=clock,
        llm=fake_llm,
        subscriptions=fake_subscriptions,
        billing_submission=billing_submission or NullBillingRecordSubmission(),
        hasher=hasher or fast_hasher(),
        storage=file_storage,
        document_changes=changes,
        pseudonymizer=pseudonymizer,
        agent_store=store,
        llm_binder=llm_binder or UnmeteredBinder(),
        suspicious_sources=InMemorySuspiciousSources(),
        action_executors=action_executors,
        chat_admission=chat_admission,
        audio_store=audio,
        auth_limits=auth_limits,
    )
    if on_shutdown is None:
        app = create_app(resolved, services, static_dir=static_dir)
    else:
        app = create_app(resolved, services, static_dir=static_dir, on_shutdown=on_shutdown)
    # Una IP por arnés: las pruebas con PostgreSQL comparten los contadores de intentos.
    ip = client_ip or f"198.18.{randrange(256)}.{randrange(256)}"
    with TestClient(app, base_url=base_url, client=(ip, 50000)) as client:
        assert client.portal is not None
        email_jobs = EmailJobs(factory)
        client.portal.call(email_jobs.skip_queued)
        yield Harness(
            client=client,
            settings=resolved,
            email=email,
            llm=fake_llm,
            clock=clock,
            uow_factory=factory,
            storage=file_storage,
            document_changes=changes,
            subscriptions=fake_subscriptions,
            agent_store=store,
            audio_store=audio,
            email_jobs=email_jobs,
            send_email=SendAccountEmail(
                factory, email_port or email, clock, AccountLinkBuilder(resolved.public_base_url)
            ),
        )


def parse_sse(body: str) -> list[tuple[str, str]]:
    """Convierte un cuerpo SSE en una lista de (evento, data)."""
    events: list[tuple[str, str]] = []
    for block in body.split("\n\n"):
        if not block.strip():
            continue
        fields = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((fields["event"], fields["data"]))
    return events


def set_cookie_headers(response: httpx2.Response, name: str) -> list[str]:
    return [
        value for value in response.headers.get_list("set-cookie") if value.startswith(f"{name}=")
    ]
