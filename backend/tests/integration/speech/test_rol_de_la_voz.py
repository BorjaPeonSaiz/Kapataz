"""El rol del worker de la voz, ``kapataz_voice``, y la tabla sin WAL (migración 0027).

S9-01 (revisión de seguridad del Bloque 9): ``kapataz-voz`` ya no usa el rol de
la app. Si un fallo nativo de Whisper lo comprometiera, podría fijar cualquier
cuenta, pero solo vería el estado de las transcripciones: ni el texto que han
dictado otros, ni ninguna otra tabla, ni podría encolar tareas.

S9-04: ``transcriptions`` es ``UNLOGGED``: el texto dictado no entra en el WAL.
"""

import asyncio

import pytest

from tests.integration.conftest import OWNER_ROLE, VOICE_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.integration.persistence.sql_support import attempt
from tests.integration.speech.conftest import wav

pytestmark = [pytest.mark.req("RF-VO-03"), pytest.mark.owasp("A01")]

_READABLE = {
    "id",
    "tenant_id",
    "user_id",
    "status",
    "duration_ms",
    "created_at",
    "failure",
    "finished_at",
    "delivered_at",
}
_WRITABLE = {"status", "text", "failure", "finished_at"}
_DENIED = "42501"


def _column_privileges(database, privilege: str) -> set[str]:
    rows = run_sql(
        database,
        OWNER_ROLE,
        "SELECT attname FROM pg_attribute "
        "WHERE attrelid = 'public.transcriptions'::regclass AND attnum > 0 "
        "AND NOT attisdropped AND has_column_privilege(:role, attrelid, attnum, :privilege)",
        {"role": VOICE_ROLE, "privilege": privilege},
    )
    return {row.attname for row in rows}


def test_la_voz_lee_el_estado_pero_no_el_texto(database):
    assert _column_privileges(database, "SELECT") == _READABLE
    assert _column_privileges(database, "UPDATE") == _WRITABLE
    [(insert, delete, truncate)] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT has_table_privilege(:role, 'public.transcriptions', 'INSERT'), "
        "has_table_privilege(:role, 'public.transcriptions', 'DELETE'), "
        "has_table_privilege(:role, 'public.transcriptions', 'TRUNCATE')",
        {"role": VOICE_ROLE},
    )
    assert (insert, delete, truncate) == (False, False, False)


@pytest.mark.req("RN-10")
def test_la_voz_no_lee_el_texto_de_ninguna_cuenta(database, voice):
    user = voice.user()
    transcription = asyncio.run(voice.start().execute(user, wav()))
    asyncio.run(voice.run().execute(user.tenant_id, transcription.id))

    for statement in (
        "SELECT text FROM transcriptions WHERE id = :id",
        "SELECT * FROM transcriptions WHERE id = :id",
        "UPDATE transcriptions SET delivered_at = now() WHERE id = :id",
        "DELETE FROM transcriptions WHERE id = :id",
    ):
        error = attempt(
            database, VOICE_ROLE, [(statement, {"id": transcription.id})], tenant_id=user.tenant_id
        )
        assert error is not None, statement
        assert error.sqlstate == _DENIED, statement
    # El texto sigue ahí para la api, que lo entrega.
    assert asyncio.run(voice.get().execute(user, transcription.id)).text


def test_la_voz_no_tiene_ninguna_otra_tabla_de_public(database):
    rows = run_sql(
        database,
        OWNER_ROLE,
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'S') "
        "AND (has_table_privilege(:role, c.oid, 'SELECT, INSERT, UPDATE, DELETE, TRUNCATE') "
        "OR EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attnum > 0 "
        "AND has_column_privilege(:role, c.oid, a.attnum, 'SELECT, INSERT, UPDATE')))",
        {"role": VOICE_ROLE},
    )
    assert {row.relname for row in rows} == {"transcriptions"}


def test_la_voz_no_encola_tareas(database):
    """Toma y termina las suyas, pero no inserta tareas ni periódicas: no tiene periódicas."""
    [(jobs, defers, workers, events)] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT has_table_privilege(:role, 'procrastinate.procrastinate_jobs', 'INSERT'), "
        "has_table_privilege(:role, 'procrastinate.procrastinate_periodic_defers', 'INSERT'), "
        "has_table_privilege(:role, 'procrastinate.procrastinate_workers', 'INSERT'), "
        "has_table_privilege(:role, 'procrastinate.procrastinate_events', 'INSERT')",
        {"role": VOICE_ROLE},
    )
    assert (jobs, defers) == (False, False)
    # Registrarse como worker y los eventos que escriben los triggers de la cola.
    assert (workers, events) == (True, True)
    error = attempt(
        database,
        VOICE_ROLE,
        [
            (
                (
                    "INSERT INTO procrastinate.procrastinate_jobs (queue_name, task_name) "
                    "VALUES ('mantenimiento', 'kapataz.purge_conversations')"
                ),
                {},
            )
        ],
    )
    assert error is not None
    assert error.sqlstate == _DENIED


def test_las_transcripciones_no_pasan_por_el_wal(database):
    [(persistence,)] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT relpersistence::text FROM pg_class WHERE oid = 'public.transcriptions'::regclass",
    )
    assert persistence == "u"
