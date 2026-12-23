"""La tabla ``transcriptions`` y su repositorio con PostgreSQL (migración 0026, ADR-024, D7).

- RLS: una cuenta no ve ni toca las transcripciones de otra (RN-10).
- Una en curso por usuario la garantiza el índice único parcial, también con
  dos subidas a la vez (otra pestaña).
- El tope diario suma el audio de la cuenta del día y el de su espacio de
  demostración, con el tope bloqueado: dos subidas a la vez no pasan las dos
  (S9-03).
- La app solo puede cambiar el estado, el texto, el motivo y las horas.
- El usuario tiene que ser de la cuenta o de su cuenta padre (``KZA02``).
"""

import asyncio
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest

from kapataz.domain.accounts.model import Tenant, TenantId
from kapataz.domain.speech.errors import (
    TranscriptionInProgressError,
    TranscriptionNotFoundError,
    VoiceDailyLimitReachedError,
)
from kapataz.domain.speech.quota import voice_day_start
from kapataz.domain.speech.transcription import TEXT_LIFETIME, TranscriptionStatus
from tests.integration.conftest import APP_ROLE
from tests.integration.persistence.sql_support import attempt
from tests.integration.speech.conftest import NOW, wav

pytestmark = pytest.mark.req("RF-VO-01")


@pytest.mark.req("RN-10")
def test_otra_cuenta_no_ve_ni_cancela_la_transcripcion(voice):
    mine = voice.user()
    other = voice.user()
    transcription = asyncio.run(voice.start().execute(mine, wav()))

    async def other_reads():
        async with voice.factory() as uow:
            await uow.set_tenant(other.tenant_id)
            return await uow.transcriptions.get_for_update(transcription.id)

    assert asyncio.run(other_reads()) is None
    with pytest.raises(TranscriptionNotFoundError):
        asyncio.run(voice.get().execute(other, transcription.id))
    # La tarea con otra cuenta tampoco la encuentra: no transcribe nada.
    result = asyncio.run(voice.run().execute(other.tenant_id, transcription.id))
    assert result.status is None
    assert voice.transcriber.received == []


@pytest.mark.owasp("LLM10")
def test_dos_subidas_a_la_vez_del_mismo_usuario_solo_entra_una(voice):
    user = voice.user()
    start = voice.start()

    async def both():
        return await asyncio.gather(
            start.execute(user, wav()), start.execute(user, wav()), return_exceptions=True
        )

    results = asyncio.run(both())

    assert sum(isinstance(r, TranscriptionInProgressError) for r in results) == 1
    assert len(voice.audio_files()) == 1


@pytest.mark.owasp("LLM10")
def test_el_tope_diario_suma_el_audio_del_dia_de_la_cuenta(voice):
    user = voice.user()
    start = voice.start(daily_seconds=5)
    first = asyncio.run(start.execute(user, wav(3)))
    asyncio.run(voice.run().execute(user.tenant_id, first.id))

    with pytest.raises(VoiceDailyLimitReachedError):
        asyncio.run(start.execute(user, wav(3)))

    async def used():
        async with voice.factory() as uow:
            await uow.set_tenant(user.tenant_id)
            return await uow.transcriptions.audio_ms_since(voice_day_start(voice.clock.now()))

    assert asyncio.run(used()) == 3000
    asyncio.run(start.execute(voice.user(), wav(3)))  # otra cuenta, otro tope


async def _demo_space(voice, parent: TenantId) -> TenantId:
    """El espacio de ``parent``, dado de alta como lo hace la app (id derivado, ADR-024)."""
    async with voice.factory() as uow:
        await uow.set_tenant(parent)
        tenant = await uow.accounts.get_tenant(parent)
        assert tenant is not None
        demo = Tenant.demo_of(tenant, NOW)
        await uow.accounts.add_tenant(demo)
        await uow.commit()
    return demo.id


@pytest.mark.owasp("LLM10")
def test_el_tope_diario_suma_la_cuenta_y_su_demostracion_con_rls(voice):
    # S9-03: cada espacio se suma con el suyo fijado; la demostración no dobla el tope.
    owner = voice.user()
    demo = asyncio.run(_demo_space(voice, owner.tenant_id))
    in_demo = replace(owner, tenant_id=demo, demo_of=owner.tenant_id)
    start = voice.start(daily_seconds=5)
    in_demo_first = asyncio.run(start.execute(in_demo, wav(3)))
    asyncio.run(voice.run().execute(demo, in_demo_first.id))

    with pytest.raises(VoiceDailyLimitReachedError):
        asyncio.run(start.execute(owner, wav(3)))

    asyncio.run(start.execute(owner, wav(2)))


@pytest.mark.owasp("LLM10")
def test_dos_subidas_a_la_vez_de_la_cuenta_no_pasan_las_dos_el_tope(voice):
    # S9-03: sin el bloqueo, cada una sumaría sin ver la otra y entrarían las dos.
    first = voice.user()
    second = voice.user(first.tenant_id)
    start = voice.start(daily_seconds=5)

    async def both():
        return await asyncio.gather(
            start.execute(first, wav(3)), start.execute(second, wav(3)), return_exceptions=True
        )

    results = asyncio.run(both())

    assert sum(isinstance(r, VoiceDailyLimitReachedError) for r in results) == 1
    assert len(voice.audio_files()) == 1


def test_la_limpieza_falla_las_atascadas_y_borra_las_filas_viejas(voice):
    user = voice.user()
    stuck = asyncio.run(voice.start().execute(user, wav()))
    voice.clock.advance(TEXT_LIFETIME)

    async def purge(cutoff_days: int):
        async with voice.factory() as uow:
            await uow.set_tenant(user.tenant_id)
            now = voice.clock.now()
            failed = await uow.transcriptions.fail_active_created_before(now - TEXT_LIFETIME, now)
            deleted = await uow.transcriptions.delete_created_before(
                now - timedelta(days=cutoff_days)
            )
            stuck_now = await uow.transcriptions.get_for_update(stuck.id)
            await uow.commit()
        return failed, deleted, stuck_now

    failed, deleted, stuck_now = asyncio.run(purge(1))
    assert (failed, deleted) == (1, 0)
    assert stuck_now.status is TranscriptionStatus.FAILED
    voice.clock.advance(timedelta(days=2))
    assert asyncio.run(purge(1))[1] == 1


@pytest.mark.req("RN-10")
def test_la_app_no_cambia_la_cuenta_el_usuario_ni_la_duracion(database, voice):
    user = voice.user()
    transcription = asyncio.run(voice.start().execute(user, wav()))

    for column, value in (
        ("tenant_id", uuid4()),
        ("user_id", uuid4()),
        ("duration_ms", 1000),
        ("created_at", voice.clock.now()),
    ):
        update = f"UPDATE transcriptions SET {column} = :value WHERE id = :id"
        error = attempt(
            database,
            APP_ROLE,
            [(update, {"value": value, "id": transcription.id})],
            tenant_id=user.tenant_id,
        )
        assert error is not None, column
        assert error.sqlstate == "42501", column


def test_el_usuario_tiene_que_ser_de_la_cuenta(database, voice):
    mine = voice.user()
    stranger = voice.user()

    insert = (
        "INSERT INTO transcriptions (id, tenant_id, user_id, status, duration_ms, created_at) "
        "VALUES (:id, :tenant, :user, 'queued', 3000, now())"
    )
    error = attempt(
        database,
        APP_ROLE,
        [(insert, {"id": uuid4(), "tenant": mine.tenant_id, "user": stranger.user_id})],
        tenant_id=mine.tenant_id,
    )

    assert error is not None
    assert error.sqlstate == "KZA02"


@pytest.mark.parametrize(
    ("values", "check"),
    [
        ("'done', 3000, 'texto', NULL, NULL", "ck_transcriptions_finished_at"),
        ("'queued', 3000, 'texto', NULL, NULL", "ck_transcriptions_text"),
        ("'failed', 3000, NULL, NULL, now()", "ck_transcriptions_failure"),
        ("'queued', 400, NULL, NULL, NULL", "ck_transcriptions_duration_ms"),
    ],
    ids=["terminada-sin-hora", "texto-en-cola", "fallida-sin-motivo", "demasiado-corta"],
)
def test_los_check_atan_los_estados(database, voice, values, check):
    user = voice.user()
    insert = (
        "INSERT INTO transcriptions "
        "(id, tenant_id, user_id, status, duration_ms, text, failure, finished_at, created_at) "
        f"VALUES (:id, :tenant, :user, {values}, now())"
    )

    error = attempt(
        database,
        APP_ROLE,
        [(insert, {"id": uuid4(), "tenant": user.tenant_id, "user": user.user_id})],
        tenant_id=user.tenant_id,
    )

    assert error is not None
    assert error.sqlstate == "23514"
    assert check in error.message
