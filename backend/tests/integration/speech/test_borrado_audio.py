"""El audio se borra al transcribir, también si falla, y el texto al entregarlo (RF-VO-03, ADR-011).

Contra PostgreSQL y con el almacén de verdad (``TmpfsAudioStore``) en una
carpeta temporal: tras transcribir, y tras forzar un fallo, el fichero de
audio no existe; tras entregar el texto, la fila queda sin él; sin recoger,
lo borra la limpieza a los 15 minutos (reloj parado).
"""

import asyncio

import pytest

from kapataz.application.use_cases.speech.purge_transcriptions import PurgeTranscriptions
from kapataz.domain.speech.transcription import TEXT_LIFETIME
from tests.integration.conftest import OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.integration.speech.conftest import wav

pytestmark = pytest.mark.req("RF-VO-03")

_ROW = (
    "SELECT status, text IS NULL, failure, delivered_at IS NOT NULL "
    "FROM transcriptions WHERE id = :id"
)


def _row(database, transcription_id):
    [row] = run_sql(database, OWNER_ROLE, _ROW, {"id": transcription_id})
    return tuple(row)


def test_tras_transcribir_el_audio_no_existe(database, voice):
    user = voice.user()
    transcription = asyncio.run(voice.start().execute(user, wav()))
    assert voice.audio_files() == [f"{transcription.id}.wav"]

    asyncio.run(voice.run().execute(user.tenant_id, transcription.id))

    assert voice.audio_files() == []
    assert _row(database, transcription.id) == ("done", False, None, False)


def test_tras_un_fallo_el_audio_tampoco_existe(database, voice):
    voice.transcriber.fail = True
    user = voice.user()
    transcription = asyncio.run(voice.start().execute(user, wav()))

    asyncio.run(voice.run().execute(user.tenant_id, transcription.id))

    assert voice.audio_files() == []
    assert _row(database, transcription.id) == ("failed", True, "fallo-de-transcripcion", False)


def test_al_entregar_el_texto_la_fila_queda_sin_el(database, voice):
    user = voice.user()
    transcription = asyncio.run(voice.start().execute(user, wav()))
    asyncio.run(voice.run().execute(user.tenant_id, transcription.id))

    delivered = asyncio.run(voice.get().execute(user, transcription.id))

    assert delivered.text == voice.transcriber.text
    assert _row(database, transcription.id) == ("done", True, None, True)


def test_sin_recoger_la_limpieza_borra_el_texto_a_los_15_minutos(database, voice):
    user = voice.user()
    transcription = asyncio.run(voice.start().execute(user, wav()))
    asyncio.run(voice.run().execute(user.tenant_id, transcription.id))
    purge = PurgeTranscriptions(voice.factory, voice.clock)

    voice.clock.advance(TEXT_LIFETIME / 2)
    early = asyncio.run(purge.execute(user.tenant_id))
    assert _row(database, transcription.id)[1] is False
    voice.clock.advance(TEXT_LIFETIME / 2)
    late = asyncio.run(purge.execute(user.tenant_id))

    assert (early.cleared, late.cleared) == (0, 1)
    assert _row(database, transcription.id) == ("done", True, None, False)
