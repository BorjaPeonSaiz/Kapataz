"""Pruebas de la voz contra PostgreSQL real (ADR-011, ADR-024, ADR-026).

Cada prueba crea sus cuentas y sus usuarios en la base de datos compartida de
la sesión. La api va con el rol de la app y ``RunTranscription``, con el del
worker de la voz (``kapataz_voice``, migración 0027), como en Compose. El
audio va a una carpeta temporal con ``TmpfsAudioStore``: el almacén de verdad,
sobre disco en lugar de un tmpfs.
"""

import asyncio
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from kapataz.application.use_cases.speech.get_transcription import GetTranscription
from kapataz.application.use_cases.speech.run_transcription import RunTranscription
from kapataz.application.use_cases.speech.start_transcription import StartTranscription
from kapataz.domain.accounts.model import AuthenticatedUser, SessionId, TenantId
from kapataz.domain.speech.quota import VoiceDailyQuota
from kapataz.domain.speech.wav import wav_bytes
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from kapataz.infrastructure.speech.audio_store import TmpfsAudioStore
from kapataz.infrastructure.speech.fake_transcription import FakeTranscription
from kapataz.infrastructure.speech.vocabulary import load_trade_vocabulary
from tests.billing_support import add_account_user, create_account
from tests.integration.conftest import APP_ROLE, VOICE_ROLE, TestDatabase

NOW = datetime(2026, 12, 22, 10, 0, tzinfo=UTC)


def wav(seconds: float = 2) -> bytes:
    return wav_bytes(b"\x01\x00" * round(seconds * 16_000))


@pytest.fixture
def app_factory(database: TestDatabase) -> Iterator[SqlAlchemyUnitOfWorkFactory]:
    """Unidad de trabajo real con el rol de la app (sin BYPASSRLS)."""
    engine = database.engine(APP_ROLE)
    yield SqlAlchemyUnitOfWorkFactory(engine)
    asyncio.run(engine.dispose())


@pytest.fixture
def voice_factory(database: TestDatabase) -> Iterator[SqlAlchemyUnitOfWorkFactory]:
    """Unidad de trabajo real con el rol del worker de la voz (``kapataz_voice``)."""
    engine = database.engine(VOICE_ROLE)
    yield SqlAlchemyUnitOfWorkFactory(engine)
    asyncio.run(engine.dispose())


@dataclass
class VoiceSql:
    factory: SqlAlchemyUnitOfWorkFactory
    # La de kapataz-voz: solo para RunTranscription.
    voice_factory: SqlAlchemyUnitOfWorkFactory
    clock: FrozenClock
    audio: TmpfsAudioStore
    audio_dir: Path
    transcriber: FakeTranscription

    def user(self, tenant_id: TenantId | None = None) -> AuthenticatedUser:
        tenant = tenant_id or asyncio.run(create_account(self.factory, with_professional=False))
        user_id = asyncio.run(add_account_user(self.factory, tenant))
        return AuthenticatedUser(
            user_id=user_id,
            tenant_id=tenant,
            email="voz@example.com",
            session_id=SessionId(uuid4()),
        )

    def start(self, daily_seconds: int = 1800) -> StartTranscription:
        return StartTranscription(
            self.factory,
            self.clock,
            self.audio,
            FakeSubscriptions(),
            VoiceDailyQuota(daily_seconds),
        )

    def run(self) -> RunTranscription:
        return RunTranscription(
            self.voice_factory, self.clock, self.audio, self.transcriber, load_trade_vocabulary()
        )

    def get(self) -> GetTranscription:
        return GetTranscription(self.factory, self.clock)

    def audio_files(self) -> list[str]:
        if not self.audio_dir.exists():
            return []
        return sorted(path.name for path in self.audio_dir.iterdir())


@pytest.fixture
def voice(
    app_factory: SqlAlchemyUnitOfWorkFactory,
    voice_factory: SqlAlchemyUnitOfWorkFactory,
    tmp_path: Path,
) -> VoiceSql:
    audio_dir = tmp_path / "audio"
    return VoiceSql(
        factory=app_factory,
        voice_factory=voice_factory,
        clock=FrozenClock(NOW),
        audio=TmpfsAudioStore(audio_dir),
        audio_dir=audio_dir,
        transcriber=FakeTranscription(),
    )
