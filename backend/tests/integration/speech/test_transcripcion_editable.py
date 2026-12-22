"""El endpoint devuelve el texto y no envía nada al chat (RF-VO-02, ADR-011, D4).

Contra PostgreSQL: se sube el WAV, el worker (``RunTranscription`` con
``FakeTranscription``) lo transcribe y la consulta devuelve el texto para la
caja del chat. No se crea ninguna conversación ni se llama al modelo: el
usuario lo revisa y lo envía él. Desde otra cuenta, 404.
"""

import asyncio
from uuid import UUID

import pytest

from kapataz.application.use_cases.speech.run_transcription import RunTranscription
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.speech.ids import TranscriptionId
from kapataz.infrastructure.persistence.database import SqlDatabaseProbe
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from kapataz.infrastructure.speech.audio_store import TmpfsAudioStore
from kapataz.infrastructure.speech.fake_transcription import DEFAULT_FAKE_TEXT, FakeTranscription
from tests.documents_api_support import log_in, switch_to
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.integration.speech.conftest import wav
from tests.support import harness

pytestmark = pytest.mark.req("RF-VO-02")

PATH = "/api/transcriptions"


def test_el_texto_vuelve_editable_y_no_llega_al_chat(database, tmp_path):
    engine = database.engine(APP_ROLE)
    factory = SqlAlchemyUnitOfWorkFactory(engine)
    audio = TmpfsAudioStore(tmp_path)
    with harness(
        uow_factory=factory, database_probe=SqlDatabaseProbe(engine), audio_store=audio
    ) as h:
        tenant = log_in(h, "voz-sql@example.com")
        response = h.client.post(
            PATH, content=wav(), headers={**h.write_headers(), "content-type": "audio/wav"}
        )
        assert response.status_code == 202, response.text
        transcription_id = response.json()["id"]
        run = RunTranscription(factory, h.clock, audio, FakeTranscription(), "oficio")
        asyncio.run(run.execute(TenantId(tenant), TranscriptionId(UUID(transcription_id))))
        done = h.client.get(f"{PATH}/{transcription_id}")
        switch_to(h, "otra-voz-sql@example.com")
        foreign = h.client.get(f"{PATH}/{transcription_id}")
    asyncio.run(engine.dispose())

    assert done.json()["text"] == DEFAULT_FAKE_TEXT
    assert foreign.status_code == 404
    assert h.llm.received == []  # type: ignore[attr-defined]
    [(conversations,)] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT count(*) FROM conversations WHERE tenant_id = :tenant",
        {"tenant": tenant},
    )
    assert conversations == 0
