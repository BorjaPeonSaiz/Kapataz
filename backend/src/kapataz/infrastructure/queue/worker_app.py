"""El worker de la cola: app de procrastinate, tarea de ingesta y latido (ADR-026).

procrastinate vive en su propio esquema de PostgreSQL (``procrastinate``,
migración 0006): sus tablas no son de negocio y no se mezclan con las de
``public``, que llevan RLS. Su conexión usa ese esquema en el ``search_path``.

La tarea de ingesta recibe solo identificadores (``tenant_id`` y
``document_id``). Fija la cuenta como una petición (ADR-024): ``IngestDocument``
abre cada transacción con ``set_tenant``, así que la tarea no ve nada de otra
cuenta, y una tarea sin cuenta válida se rechaza sin tocar datos de negocio.

La tarea de indexado (cola «indexado», ADR-007) trocea y vectoriza un
documento aprobado (``IndexHistoricalDocument``), con los mismos argumentos y
las mismas reglas de cuenta. En la misma cola, ``kapataz.index_quote`` hace lo
mismo con un presupuesto que se acaba de enviar (``IndexQuote``), y
``kapataz.index_invoice``, con una factura que se acaba de emitir
(``IndexInvoice``).

La tarea periódica de retención (cola «mantenimiento», cada día) borra lo
que pasa de 90 días de las conversaciones del chat, cuenta por cuenta y con
cada cuenta fijada en su transacción (``PurgeExpiredConversations``). No
recibe argumentos más allá de la hora que pone procrastinate.

La tarea periódica de caducidad (cola «mantenimiento», cada día) pasa a
«Caducado» los presupuestos enviados cuya validez ya pasó, cuenta por cuenta
y con el actor ``system`` en el registro (``ExpireQuotes``, ADR-034).

La tarea periódica de las fotos (cola «mantenimiento», cada hora) borra las
que llevan más de un día sin convertir (``SweepOrphanPhotos``, RF-IN-10).

La tarea de la voz (cola «transcripcion», ADR-011) la atiende solo el
worker ``kapataz-voz`` (``run_voice_worker``): transcribe un audio con
``RunTranscription`` y, cada pocos minutos, barre del tmpfs el audio que dejó
un contenedor muerto (``SweepOrphanAudio``). ``kapataz-voz`` usa su propia app
(``build_voice_procrastinate_app``), sin periódicas: el barrido lo encola el
worker general, y el rol de la voz no encola nada (S9-01). El worker general limpia las
transcripciones de cada cuenta en «mantenimiento» (``PurgeTranscriptions``).
Ningún log lleva el texto transcrito.

Los emails de la cuenta (cola «correo», ``SendAccountEmail``, ADR-025) los
atiende el mismo proceso con otro worker aparte, para que un enlace no espere a
que acabe un PDF con OCR. La tarea de limpieza del acceso (cola
«mantenimiento», cada hora) borra las peticiones y los contadores de más de 24
horas (``PurgeAccessData``). Y otra, también cada hora, borra las carpetas de las
cuentas borradas que el disco no dejó borrar en su momento (``PurgeAccountFiles``,
ADR-039).

Los logs llevan la cuenta, el documento, el intento, el resultado y la
duración; nunca el nombre del fichero ni nada del contenido (ADR-015). De un
error inesperado se registra solo su tipo: su mensaje podría llevar datos.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable, Coroutine
from pathlib import Path
from typing import Any
from uuid import UUID

import procrastinate
import structlog
from procrastinate.jobs import Job, Status
from procrastinate.tasks import Task
from sqlalchemy.engine import make_url

from kapataz.application.ports.email import AccountEmailKind
from kapataz.application.ports.persistence import DatabaseProbe
from kapataz.application.use_cases.documents.sweep_orphan_photos import SweepOrphanPhotos
from kapataz.application.use_cases.ingest_document import (
    IngestDocument,
    IngestionResult,
    RetryIngestionError,
)
from kapataz.application.use_cases.platform.check_newest_opus import CheckNewestOpus
from kapataz.application.use_cases.purge_access_data import PurgeAccessData
from kapataz.application.use_cases.purge_account_files import PurgeAccountFiles
from kapataz.application.use_cases.purge_expired_conversations import PurgeExpiredConversations
from kapataz.application.use_cases.quotes.expire_quotes import ExpireQuotes
from kapataz.application.use_cases.search.index_document import (
    IndexHistoricalDocument,
    IndexingResult,
)
from kapataz.application.use_cases.search.index_invoice import IndexInvoice
from kapataz.application.use_cases.search.index_quote import IndexQuote
from kapataz.application.use_cases.send_account_email import SendAccountEmail
from kapataz.application.use_cases.speech.purge_transcriptions import (
    PurgeTranscriptions,
    SweepOrphanAudio,
)
from kapataz.application.use_cases.speech.run_transcription import RunTranscription
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.ids import InvoiceId, QuoteId
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import FailureReason
from kapataz.domain.speech.ids import TranscriptionId
from kapataz.infrastructure.queue.sql_queue import (
    EMAIL_QUEUE,
    INDEX_DOCUMENT_TASK,
    INDEX_INVOICE_TASK,
    INDEX_QUOTE_TASK,
    INDEXING_QUEUE,
    INGEST_DOCUMENT_TASK,
    INGESTION_QUEUE,
    PROCRASTINATE_SCHEMA,
    SEND_EMAIL_TASK,
    TRANSCRIBE_TASK,
    TRANSCRIPTION_QUEUE,
)

MAINTENANCE_QUEUE = "mantenimiento"
WORKER_QUEUES = (INGESTION_QUEUE, INDEXING_QUEUE, MAINTENANCE_QUEUE)
INGEST_CONTEXT_KEY = "ingest_document"
INDEX_CONTEXT_KEY = "index_document"
INDEX_QUOTE_CONTEXT_KEY = "index_quote"
INDEX_INVOICE_CONTEXT_KEY = "index_invoice"
RETENTION_CONTEXT_KEY = "purge_conversations"
PURGE_CONVERSATIONS_TASK = "kapataz.purge_conversations"
# Cada día a las 3:17 UTC, de madrugada en España y fuera de la hora en punto.
PURGE_CONVERSATIONS_CRON = "17 3 * * *"
EXPIRY_CONTEXT_KEY = "expire_quotes"
EXPIRE_QUOTES_TASK = "kapataz.expire_quotes"
# Cada día a las 23:07 UTC: ya es el día siguiente en España (UTC+1 o +2), así
# que caduca lo que venció ayer en cuanto el día empieza, y no a la hora en punto.
EXPIRE_QUOTES_CRON = "7 23 * * *"
# Voz (ADR-011): el texto no recogido se borra a los 15 minutos (RF-VO-03), así
# que la limpieza pasa cada 5; la api tampoco entrega uno caducado.
PURGE_TRANSCRIPTIONS_CONTEXT_KEY = "purge_transcriptions"
PURGE_TRANSCRIPTIONS_TASK = "kapataz.purge_transcriptions"
PURGE_TRANSCRIPTIONS_CRON = "*/5 * * * *"
# Fotos sin convertir (RF-IN-10): cada hora, fuera de la hora en punto.
SWEEP_PHOTOS_CONTEXT_KEY = "sweep_photos"
SWEEP_PHOTOS_TASK = "kapataz.sweep_photos"
SWEEP_PHOTOS_CRON = "41 * * * *"
TRANSCRIBE_CONTEXT_KEY = "transcribe"
SWEEP_AUDIO_CONTEXT_KEY = "sweep_audio"
SWEEP_AUDIO_TASK = "kapataz.sweep_audio"
SWEEP_AUDIO_CRON = "*/5 * * * *"
VOICE_WORKER_QUEUES = (TRANSCRIPTION_QUEUE,)
# Emails de la cuenta (F-03, ADR-025).
EMAIL_WORKER_QUEUES = (EMAIL_QUEUE,)
SEND_EMAIL_CONTEXT_KEY = "send_account_email"
# Peticiones y contadores del acceso (ADR-025): se borran a las 24 horas, así que
# la limpieza pasa cada hora, fuera de la hora en punto.
PURGE_ACCESS_CONTEXT_KEY = "purge_access_data"
PURGE_ACCESS_TASK = "kapataz.purge_access_data"
PURGE_ACCESS_CRON = "23 * * * *"
# Carpetas de cuentas ya borradas (ADR-039): lo que no se pudo borrar al momento.
PURGE_FILES_CONTEXT_KEY = "purge_account_files"
PURGE_FILES_TASK = "kapataz.purge_account_files"
PURGE_FILES_CRON = "53 * * * *"
# Si hay un Opus nuevo (ADR-005): una vez al día, a las 6:47 UTC. No gasta tokens.
CHECK_OPUS_CONTEXT_KEY = "check_newest_opus"
CHECK_OPUS_TASK = "kapataz.check_newest_opus"
CHECK_OPUS_CRON = "47 6 * * *"


class IndexingFailedError(Exception):
    """El indexado ha fallado. Solo lleva el tipo del error: el mensaje podría llevar datos."""


# Indexado: un reintento, a los 5 s, ante un fallo inesperado (la base de
# datos, por ejemplo). Un modelo de embeddings caído no es un fallo: se indexa
# solo el texto. Tiempo máximo de una tarea: 50 fragmentos con jina en una CPU
# tardan unos segundos; 5 minutos solo se agotan si algo se ha colgado.
#
# Límite (S5-01): el tiempo máximo cancela la espera, no el hilo de
# ``asyncio.to_thread`` donde calcula ONNX; Python no puede parar ese hilo.
# Por eso LocalEmbeddings calcula cada fragmento en su propio hilo: tras el
# corte solo sigue calculando uno, con el modelo bloqueado, y la tarea
# siguiente espera a que acabe. Si una llamada nativa se colgara para
# siempre, el modelo quedaría bloqueado: cada indexado siguiente agotaría su
# tiempo y dejaría otro hilo del ejecutor esperando, y con el ejecutor lleno
# se pararían también la ingesta y el latido (el healthcheck daría el worker
# por caído) hasta reiniciarlo. Cortarla de verdad exige llevar el modelo a
# otro proceso; queda anotado en docs/pendientes.md (Bloque 10, S5-01).
INDEXING_RETRY = procrastinate.RetryStrategy(
    max_attempts=1, wait=5, retry_exceptions={IndexingFailedError}
)
INDEXING_TIMEOUT_SECONDS = 300.0

# Reintentos de la ingesta: 4 después del primero, con espera exponencial
# (5 s, 25 s, 125 s y 625 s; unos 13 minutos en total). Cubre una caída breve
# de la API de Claude (RNF-08) sin dejar el documento en cola indefinidamente.
MAX_RETRIES = 4
INGESTION_RETRY = procrastinate.RetryStrategy(
    max_attempts=MAX_RETRIES,
    exponential_wait=5,
    retry_exceptions={RetryIngestionError},
)


class RetryEmailError(Exception):
    """El email no ha salido. Sin el error de origen: el del SMTP lleva el destinatario."""


# Reintentos de un email: 4 después del primero, a los 5, 25, 125 y 625 s, como
# la ingesta. Cubre una caída breve del SMTP; después, el usuario pide otro.
EMAIL_RETRY = procrastinate.RetryStrategy(
    max_attempts=MAX_RETRIES, exponential_wait=5, retry_exceptions={RetryEmailError}
)

# Tiempo máximo de una tarea de ingesta entera (LLM10, RNF-08). Cada paso ya
# tiene el suyo (lectura 30 s, rasterizado 60 s y OCR 60 s por página, en
# PdfLimits y TesseractOcr; 90 s por intento a Claude, con dos reintentos del
# SDK, en ClaudeStructuredLlm), pero no la suma: con un worker que procesa una
# tarea a la vez, un documento colgado pararía la cola de todas las cuentas.
# 15 minutos son 15 veces el máximo de RNF-05 (60 s, docs/04 §4.1) y caben la
# lectura, unas diez páginas escaneadas lentas y dos llamadas con sus
# reintentos. Al agotarse, el documento queda en ``failed`` con el motivo
# interno y no se reintenta solo: repetirlo volvería a pagar las llamadas que
# ya se hicieron. El usuario puede reintentarlo a mano.
INGESTION_TIMEOUT_SECONDS = 900.0

# Latido: cada HEARTBEAT_INTERVAL el worker comprueba la base de datos y, si
# responde, toca el fichero. El healthcheck de Compose da el worker por caído
# si el fichero tiene más de HEARTBEAT_MAX_AGE (docker-compose.yml).
HEARTBEAT_FILE = Path("/tmp/kapataz-worker.heartbeat")  # noqa: S108 - tmpfs propio del contenedor
HEARTBEAT_INTERVAL_SECONDS = 15.0
HEARTBEAT_MAX_AGE_SECONDS = 60.0
# El de kapataz-voz: su propio fichero, en su propio /tmp (fase 2.3).
VOICE_HEARTBEAT_FILE = Path("/tmp/kapataz-voz.heartbeat")  # noqa: S108 - tmpfs propio del contenedor
# Una tarea en curso de un worker sin latido durante este tiempo se da por
# atascada (el worker murió a mitad) y se vuelve a encolar.
STALLED_AFTER_SECONDS = 120.0
# Tope de reencolados de una misma tarea atascada (S5-01). Una tarea que
# siempre tumba al worker (por ejemplo, por falta de memoria) volvería a la
# cola sin fin y pararía la de todas las cuentas. Con 2, una caída suelta (un
# reinicio, la memoria de otro proceso) se recupera dos veces; a la tercera,
# la tarea pasa a «failed» y, si es una ingesta, el documento queda fallido
# con motivo interno, como cualquier otro fallo, y el usuario puede
# reintentarlo. Un indexado fallido lo completa la orden de reindexado. Las
# veces se cuentan en ``procrastinate.kapataz_stalled_jobs`` (migración 0016):
# ``attempts`` suma también los reintentos normales.
MAX_STALLED_REQUEUES = 2
_COUNT_STALL = """
INSERT INTO procrastinate.kapataz_stalled_jobs AS s (job_id, stalls)
VALUES (%(job_id)s, 1)
ON CONFLICT (job_id) DO UPDATE SET stalls = s.stalls + 1
RETURNING stalls
"""

_log = structlog.get_logger("kapataz.worker")


class InvalidJobError(Exception):
    """La tarea no trae una cuenta y un documento válidos: no se ejecuta ni se reintenta."""


def procrastinate_conninfo(database_url: str) -> str:
    """URL de libpq para psycopg a partir de ``DATABASE_URL`` (con o sin ``+asyncpg``)."""
    url = make_url(database_url.replace("postgres://", "postgresql://", 1))
    if not url.drivername.startswith("postgresql"):
        msg = "Solo se admite PostgreSQL."
        raise ValueError(msg)
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


def _new_app(conninfo: str, connection_options: str) -> procrastinate.App:
    options = f"-c search_path={PROCRASTINATE_SCHEMA} {connection_options}".strip()
    connector = procrastinate.PsycopgConnector(
        conninfo=conninfo, kwargs={"options": options}, min_size=1, max_size=6
    )
    return procrastinate.App(connector=connector)


def _voice_tasks(app: procrastinate.App) -> tuple[Task[Any, Any, Any], ...]:
    """Las tareas de la cola «transcripcion». El barrido es periódico, pero lo
    encola el worker general (``build_procrastinate_app``), no ``kapataz-voz``."""
    # Sin reintentos (V8): el audio se borra en el ``finally`` de la tarea.
    transcribe = app.task(name=TRANSCRIBE_TASK, queue=TRANSCRIPTION_QUEUE, pass_context=True)(
        transcribe_task
    )
    sweep = app.task(
        name=SWEEP_AUDIO_TASK,
        queue=TRANSCRIPTION_QUEUE,
        queueing_lock=SWEEP_AUDIO_TASK,
        pass_context=True,
    )(sweep_audio_task)
    return transcribe, sweep


def build_procrastinate_app(conninfo: str, *, connection_options: str = "") -> procrastinate.App:
    """App de procrastinate con su esquema en el ``search_path`` de cada conexión.

    La de la api, el worker general y las herramientas: todas las tareas, y
    las periódicas, que encola el worker general. ``connection_options`` añade
    opciones de libpq (``-c role=…`` en las pruebas que se conectan como
    superusuario).
    """
    app = _new_app(conninfo, connection_options)
    app.task(
        name=INGEST_DOCUMENT_TASK,
        queue=INGESTION_QUEUE,
        pass_context=True,
        retry=INGESTION_RETRY,
    )(ingest_document_task)
    app.task(
        name=INDEX_DOCUMENT_TASK,
        queue=INDEXING_QUEUE,
        pass_context=True,
        retry=INDEXING_RETRY,
    )(index_document_task)
    app.task(
        name=INDEX_QUOTE_TASK,
        queue=INDEXING_QUEUE,
        pass_context=True,
        retry=INDEXING_RETRY,
    )(index_quote_task)
    app.task(
        name=INDEX_INVOICE_TASK,
        queue=INDEXING_QUEUE,
        pass_context=True,
        retry=INDEXING_RETRY,
    )(index_invoice_task)
    app.periodic(cron=PURGE_CONVERSATIONS_CRON, periodic_id="retencion-conversaciones")(
        app.task(
            name=PURGE_CONVERSATIONS_TASK,
            queue=MAINTENANCE_QUEUE,
            queueing_lock=PURGE_CONVERSATIONS_TASK,
            pass_context=True,
        )(purge_conversations_task)
    )
    app.periodic(cron=EXPIRE_QUOTES_CRON, periodic_id="caducidad-presupuestos")(
        app.task(
            name=EXPIRE_QUOTES_TASK,
            queue=MAINTENANCE_QUEUE,
            queueing_lock=EXPIRE_QUOTES_TASK,
            pass_context=True,
        )(expire_quotes_task)
    )
    app.periodic(cron=PURGE_TRANSCRIPTIONS_CRON, periodic_id="limpieza-transcripciones")(
        app.task(
            name=PURGE_TRANSCRIPTIONS_TASK,
            queue=MAINTENANCE_QUEUE,
            queueing_lock=PURGE_TRANSCRIPTIONS_TASK,
            pass_context=True,
        )(purge_transcriptions_task)
    )
    app.periodic(cron=SWEEP_PHOTOS_CRON, periodic_id="barrido-fotos")(
        app.task(
            name=SWEEP_PHOTOS_TASK,
            queue=MAINTENANCE_QUEUE,
            queueing_lock=SWEEP_PHOTOS_TASK,
            pass_context=True,
        )(sweep_photos_task)
    )
    app.task(name=SEND_EMAIL_TASK, queue=EMAIL_QUEUE, pass_context=True, retry=EMAIL_RETRY)(
        send_account_email_task
    )
    app.periodic(cron=PURGE_ACCESS_CRON, periodic_id="limpieza-acceso")(
        app.task(
            name=PURGE_ACCESS_TASK,
            queue=MAINTENANCE_QUEUE,
            queueing_lock=PURGE_ACCESS_TASK,
            pass_context=True,
        )(purge_access_data_task)
    )
    app.periodic(cron=PURGE_FILES_CRON, periodic_id="carpetas-de-cuentas-borradas")(
        app.task(
            name=PURGE_FILES_TASK,
            queue=MAINTENANCE_QUEUE,
            queueing_lock=PURGE_FILES_TASK,
            pass_context=True,
        )(purge_account_files_task)
    )
    app.periodic(cron=CHECK_OPUS_CRON, periodic_id="opus-nuevo")(
        app.task(
            name=CHECK_OPUS_TASK,
            queue=MAINTENANCE_QUEUE,
            queueing_lock=CHECK_OPUS_TASK,
            pass_context=True,
        )(check_newest_opus_task)
    )
    _, sweep = _voice_tasks(app)
    app.periodic(cron=SWEEP_AUDIO_CRON, periodic_id="barrido-audio")(sweep)
    app.periodic(cron="* * * * *", periodic_id="reencolar-atascadas")(
        app.task(
            name="kapataz.retry_stalled_jobs",
            queue=MAINTENANCE_QUEUE,
            queueing_lock="kapataz.retry_stalled_jobs",
            pass_context=True,
        )(retry_stalled_jobs)
    )
    return app


def build_voice_procrastinate_app(
    conninfo: str, *, connection_options: str = ""
) -> procrastinate.App:
    """La app de ``kapataz-voz``: solo las tareas de la voz y ninguna periódica (S9-01).

    Sin periódicas, su worker no encola nada, y su rol (``kapataz_voice``,
    migración 0027) no necesita insertar tareas: solo tomarlas y terminarlas.
    """
    app = _new_app(conninfo, connection_options)
    _voice_tasks(app)
    return app


async def ingest_document_task(
    context: procrastinate.JobContext,
    tenant_id: str | None = None,
    document_id: str | None = None,
) -> None:
    job = context.job
    log = _log.bind(use_case="IngestDocument", job_id=job.id, attempt=job.attempts + 1)
    try:
        tenant = TenantId(UUID(str(tenant_id)))
        document = SourceDocumentId(UUID(str(document_id)))
    except ValueError:
        # ADR-026: una tarea sin cuenta no toca datos de negocio.
        log.error("tarea_rechazada", motivo="sin cuenta o sin documento")  # noqa: TRY400 - sin traza: los argumentos no se registran
        msg = "La tarea de ingesta no trae una cuenta y un documento válidos."
        raise InvalidJobError(msg) from None
    ingest: IngestDocument = context.additional_context[INGEST_CONTEXT_KEY]
    final_attempt = job.attempts >= MAX_RETRIES
    log = log.bind(tenant_id=str(tenant), document_id=str(document))
    started = time.perf_counter()

    def elapsed_ms() -> int:
        return round((time.perf_counter() - started) * 1000)

    deadline = asyncio.timeout(INGESTION_TIMEOUT_SECONDS)
    try:
        async with deadline:
            result = await ingest.execute(tenant, document, final_attempt=final_attempt)
    except RetryIngestionError as retry:
        log.warning("ingesta_reintento", motivo=retry.reason.value, duracion_ms=elapsed_ms())
        raise
    except Exception as error:  # noqa: BLE001 - un fallo de un PDF no detiene la cola (RF-IN-01)
        if deadline.expired():
            # Sin reintento automático, ni siquiera antes del último intento. Sin
            # traza: podría llevar datos del documento.
            log.error(  # noqa: TRY400
                "ingesta_tiempo_agotado",
                limite_s=INGESTION_TIMEOUT_SECONDS,
                duracion_ms=elapsed_ms(),
            )
            result = await ingest.record_failure(tenant, document, FailureReason.INTERNAL)
            _log_result(log, result, elapsed_ms())
            return
        # Solo el tipo: el mensaje o la traza podrían llevar datos del documento.
        log.error(  # noqa: TRY400
            "ingesta_error_inesperado", error_type=type(error).__name__, duracion_ms=elapsed_ms()
        )
        if not final_attempt:
            raise RetryIngestionError(FailureReason.INTERNAL) from None
        result = await ingest.record_failure(tenant, document, FailureReason.INTERNAL)
    _log_result(log, result, elapsed_ms())


async def index_document_task(
    context: procrastinate.JobContext,
    tenant_id: str | None = None,
    document_id: str | None = None,
) -> None:
    """El histórico de un documento aprobado (``IndexHistoricalDocument``)."""
    index: IndexHistoricalDocument | None = context.additional_context.get(INDEX_CONTEXT_KEY)
    await _index(
        context,
        "IndexHistoricalDocument",
        tenant_id,
        ("document_id", document_id),
        None if index is None else lambda t, i: index.execute(t, SourceDocumentId(i)),
    )


async def index_quote_task(
    context: procrastinate.JobContext,
    tenant_id: str | None = None,
    quote_id: str | None = None,
) -> None:
    """La última versión enviada de un presupuesto de la app (``IndexQuote``)."""
    index: IndexQuote | None = context.additional_context.get(INDEX_QUOTE_CONTEXT_KEY)
    await _index(
        context,
        "IndexQuote",
        tenant_id,
        ("quote_id", quote_id),
        None if index is None else lambda t, i: index.execute(t, QuoteId(i)),
    )


async def index_invoice_task(
    context: procrastinate.JobContext,
    tenant_id: str | None = None,
    invoice_id: str | None = None,
) -> None:
    """Una factura emitida con la app (``IndexInvoice``)."""
    index: IndexInvoice | None = context.additional_context.get(INDEX_INVOICE_CONTEXT_KEY)
    await _index(
        context,
        "IndexInvoice",
        tenant_id,
        ("invoice_id", invoice_id),
        None if index is None else lambda t, i: index.execute(t, InvoiceId(i)),
    )


async def _index(
    context: procrastinate.JobContext,
    use_case: str,
    tenant_id: str | None,
    target: tuple[str, str | None],
    execute: Callable[[TenantId, UUID], Awaitable[IndexingResult]] | None,
) -> None:
    """Un indexado, con su tiempo máximo y sus logs. ``target`` es el argumento y su valor."""
    job = context.job
    name, value = target
    log = _log.bind(use_case=use_case, job_id=job.id, attempt=job.attempts + 1)
    try:
        tenant = TenantId(UUID(str(tenant_id)))
        target_id = UUID(str(value))
    except ValueError:
        log.error("tarea_rechazada", motivo="sin cuenta o sin documento")  # noqa: TRY400 - sin traza: los argumentos no se registran
        msg = "La tarea de indexado no trae una cuenta y un documento válidos."
        raise InvalidJobError(msg) from None
    if execute is None:
        msg = "El worker no tiene el indexado configurado."
        raise IndexingFailedError(msg)
    log = log.bind(**{"tenant_id": str(tenant), name: str(target_id)})
    started = time.perf_counter()
    try:
        async with asyncio.timeout(INDEXING_TIMEOUT_SECONDS):
            result = await execute(tenant, target_id)
    except Exception as error:  # noqa: BLE001 - solo el tipo; se reintenta una vez
        log.error(  # noqa: TRY400 - sin traza: podría llevar el texto de un fragmento
            "indexado_error_inesperado",
            error_type=type(error).__name__,
            duracion_ms=round((time.perf_counter() - started) * 1000),
        )
        raise IndexingFailedError(type(error).__name__) from None
    if result.vector_failure is not None:
        log.warning("indexado_sin_vectores", motivo=result.vector_failure)
    log.info(
        "indexado_terminado",
        estado=result.status.value,
        fragmentos=result.chunks,
        con_vectores=result.with_vectors,
        duracion_ms=round((time.perf_counter() - started) * 1000),
    )


def _log_result(log: Any, result: IngestionResult, duration_ms: int) -> None:  # noqa: ANN401 - logger de structlog
    log.info(
        "ingesta_terminada",
        estado=None if result.status is None else result.status.value,
        motivo=None if result.failure is None else result.failure.value,
        duracion_ms=duration_ms,
    )


async def purge_conversations_task(context: procrastinate.JobContext, timestamp: int) -> None:
    """Retención de 90 días de las conversaciones, cuenta por cuenta (ADR-030, ADR-024).

    Un fallo en una cuenta se registra con su tipo y no para a las demás; la
    vuelta del día siguiente lo reintenta. Los logs solo llevan la cuenta,
    cuántas filas se borraron y la duración.
    """
    del timestamp
    purge: PurgeExpiredConversations | None = context.additional_context.get(RETENTION_CONTEXT_KEY)
    log = _log.bind(use_case="PurgeExpiredConversations", job_id=context.job.id)
    if purge is None:
        log.error("retencion_sin_configurar")
        return
    started = time.perf_counter()
    failed = 0
    for tenant in await purge.accounts():
        try:
            purged = await purge.execute(tenant)
        except Exception as error:  # noqa: BLE001 - solo el tipo; mañana se reintenta
            failed += 1
            log.error(  # noqa: TRY400 - sin traza: podría llevar datos
                "retencion_error", tenant_id=str(tenant), error_type=type(error).__name__
            )
            continue
        if purged.messages or purged.conversations:
            log.info(
                "retencion_cuenta",
                tenant_id=str(tenant),
                mensajes=purged.messages,
                conversaciones=purged.conversations,
            )
    log.info(
        "retencion_terminada",
        fallidas=failed,
        duracion_ms=round((time.perf_counter() - started) * 1000),
    )


async def expire_quotes_task(context: procrastinate.JobContext, timestamp: int) -> None:
    """Caducidad diaria de los presupuestos enviados, cuenta por cuenta (ADR-034, ADR-024).

    Como la retención: un fallo en una cuenta se registra con su tipo y no
    para a las demás. Los logs llevan la cuenta, cuántos caducaron y la duración.
    """
    del timestamp
    expire: ExpireQuotes | None = context.additional_context.get(EXPIRY_CONTEXT_KEY)
    log = _log.bind(use_case="ExpireQuotes", job_id=context.job.id)
    if expire is None:
        log.error("caducidad_sin_configurar")
        return
    started = time.perf_counter()
    failed = 0
    for tenant in await expire.accounts():
        try:
            expired = await expire.execute(tenant)
        except Exception as error:  # noqa: BLE001 - solo el tipo; mañana se reintenta
            failed += 1
            log.error(  # noqa: TRY400 - sin traza: podría llevar datos
                "caducidad_error", tenant_id=str(tenant), error_type=type(error).__name__
            )
            continue
        if expired:
            log.info("caducidad_cuenta", tenant_id=str(tenant), caducados=expired)
    log.info(
        "caducidad_terminada",
        fallidas=failed,
        duracion_ms=round((time.perf_counter() - started) * 1000),
    )


async def transcribe_task(
    context: procrastinate.JobContext,
    tenant_id: str | None = None,
    transcription_id: str | None = None,
) -> None:
    """Una transcripción (``RunTranscription``). Nunca se reintenta: un fallo la deja fallida."""
    job = context.job
    log = _log.bind(use_case="RunTranscription", job_id=job.id)
    try:
        tenant = TenantId(UUID(str(tenant_id)))
        transcription = TranscriptionId(UUID(str(transcription_id)))
    except ValueError:
        log.error("tarea_rechazada", motivo="sin cuenta o sin transcripción")  # noqa: TRY400 - sin traza: los argumentos no se registran
        msg = "La tarea de transcripción no trae una cuenta y una transcripción válidas."
        raise InvalidJobError(msg) from None
    run: RunTranscription | None = context.additional_context.get(TRANSCRIBE_CONTEXT_KEY)
    if run is None:
        msg = "El worker no tiene la transcripción configurada."
        raise InvalidJobError(msg)
    log = log.bind(tenant_id=str(tenant), transcription_id=str(transcription))
    started = time.perf_counter()
    result = await run.execute(tenant, transcription)
    if result.error_type is not None:
        log.warning("transcripcion_fallo", error_type=result.error_type)
    log.info(
        "transcripcion_terminada",
        estado=None if result.status is None else result.status.value,
        motivo=None if result.failure is None else result.failure.value,
        descartada=result.discarded,
        audio_ms=result.duration_ms,
        transcripcion_ms=result.transcribe_ms,
        duracion_ms=round((time.perf_counter() - started) * 1000),
    )


async def sweep_audio_task(context: procrastinate.JobContext, timestamp: int) -> None:
    """Barre del tmpfs el audio que dejó un contenedor muerto (D3). Solo en ``kapataz-voz``."""
    del timestamp
    sweep: SweepOrphanAudio | None = context.additional_context.get(SWEEP_AUDIO_CONTEXT_KEY)
    log = _log.bind(use_case="SweepOrphanAudio", job_id=context.job.id)
    if sweep is None:
        log.error("barrido_audio_sin_configurar")
        return
    removed = await sweep.execute()
    if removed:
        log.warning("barrido_audio", ficheros=removed)


async def sweep_photos_task(context: procrastinate.JobContext, timestamp: int) -> None:
    """Borra las fotos que quedaron en disco sin convertir (RF-IN-10). Al log, solo números."""
    del timestamp
    sweep: SweepOrphanPhotos | None = context.additional_context.get(SWEEP_PHOTOS_CONTEXT_KEY)
    log = _log.bind(use_case="SweepOrphanPhotos", job_id=context.job.id)
    if sweep is None:
        log.error("barrido_fotos_sin_configurar")
        return
    result = await sweep.execute()
    if result.failed:
        log.error("barrido_fotos_incompleto", ficheros=result.removed, sin_borrar=result.failed)
    elif result.removed:
        log.warning("barrido_fotos", ficheros=result.removed)


async def purge_transcriptions_task(context: procrastinate.JobContext, timestamp: int) -> None:
    """Limpieza de las transcripciones, cuenta por cuenta (RF-VO-03, ADR-024).

    Como la retención: un fallo en una cuenta se registra con su tipo y no para
    a las demás; la vuelta siguiente lo reintenta. Solo números en los logs.
    """
    del timestamp
    purge: PurgeTranscriptions | None = context.additional_context.get(
        PURGE_TRANSCRIPTIONS_CONTEXT_KEY
    )
    log = _log.bind(use_case="PurgeTranscriptions", job_id=context.job.id)
    if purge is None:
        log.error("limpieza_transcripciones_sin_configurar")
        return
    failed = 0
    for tenant in await purge.accounts():
        try:
            purged = await purge.execute(tenant)
        except Exception as error:  # noqa: BLE001 - solo el tipo; la vuelta siguiente lo reintenta
            failed += 1
            log.error(  # noqa: TRY400 - sin traza: podría llevar datos
                "limpieza_transcripciones_error",
                tenant_id=str(tenant),
                error_type=type(error).__name__,
            )
            continue
        if purged.any:
            log.info(
                "limpieza_transcripciones_cuenta",
                tenant_id=str(tenant),
                fallidas=purged.failed,
                textos_borrados=purged.cleared,
                filas_borradas=purged.deleted,
            )
    if failed:
        log.warning("limpieza_transcripciones_terminada", fallidas=failed)


async def send_account_email_task(
    context: procrastinate.JobContext, kind: str | None = None, reference: str | None = None
) -> None:
    """Un email de la cuenta (``SendAccountEmail``). Al log, el tipo y la petición."""
    job = context.job
    log = _log.bind(use_case="SendAccountEmail", job_id=job.id, attempt=job.attempts + 1)
    try:
        email_kind = AccountEmailKind(str(kind))
        request_id = UUID(str(reference))
    except ValueError:
        log.error("tarea_rechazada", motivo="sin tipo o sin petición")  # noqa: TRY400 - sin traza: los argumentos no se registran
        msg = "La tarea de email no trae un tipo y una petición válidos."
        raise InvalidJobError(msg) from None
    send: SendAccountEmail | None = context.additional_context.get(SEND_EMAIL_CONTEXT_KEY)
    if send is None:
        msg = "El worker no tiene el envío de emails configurado."
        raise InvalidJobError(msg)
    log = log.bind(kind=email_kind.value, reference=str(request_id))
    try:
        sent = await send.execute(email_kind, request_id)
    except Exception as error:  # noqa: BLE001 - solo el tipo: el mensaje del SMTP lleva el destinatario
        log.warning("email_no_enviado", error_type=type(error).__name__)
        raise RetryEmailError(type(error).__name__) from None
    log.info("email_terminado", enviado=sent)


async def purge_access_data_task(context: procrastinate.JobContext, timestamp: int) -> None:
    """Peticiones de registro y recuperación, y contadores, de más de 24 horas (ADR-025)."""
    del timestamp
    purge: PurgeAccessData | None = context.additional_context.get(PURGE_ACCESS_CONTEXT_KEY)
    log = _log.bind(use_case="PurgeAccessData", job_id=context.job.id)
    if purge is None:
        log.error("limpieza_acceso_sin_configurar")
        return
    purged = await purge.execute()
    if purged.requests or purged.counters:
        log.info("limpieza_acceso", peticiones=purged.requests, contadores=purged.counters)


async def purge_account_files_task(context: procrastinate.JobContext, timestamp: int) -> None:
    """Las carpetas de cuentas borradas que siguen en el disco (ADR-039). Al log, solo números."""
    del timestamp
    purge: PurgeAccountFiles | None = context.additional_context.get(PURGE_FILES_CONTEXT_KEY)
    log = _log.bind(use_case="PurgeAccountFiles", job_id=context.job.id)
    if purge is None:
        log.error("carpetas_sin_configurar")
        return
    result = await purge.execute()
    if result.failed:
        log.error("carpetas_sin_borrar", borradas=result.removed, sin_borrar=result.failed)
    elif result.removed:
        log.info("carpetas_borradas", borradas=result.removed)


async def check_newest_opus_task(context: procrastinate.JobContext, timestamp: int) -> None:
    """Apunta el Opus más nuevo para que la zona avise (ADR-005). Sin clave de Claude, nada.

    Un fallo no se reintenta: mañana se vuelve a mirar, y la zona enseña cuándo fue la última.
    """
    del timestamp
    check: CheckNewestOpus | None = context.additional_context.get(CHECK_OPUS_CONTEXT_KEY)
    log = _log.bind(use_case="CheckNewestOpus", job_id=context.job.id)
    if check is None:
        log.info("opus_nuevo_sin_clave")
        return
    try:
        pending = await check.execute()
    except Exception as error:  # noqa: BLE001 - solo el tipo; un aviso no vale una tarea fallida
        log.warning("opus_nuevo_sin_comprobar", error_type=type(error).__name__)
        return
    log.info("opus_nuevo_comprobado", por_revisar=pending)


async def retry_stalled_jobs(context: procrastinate.JobContext, timestamp: int) -> None:
    """Vuelve a encolar las tareas de un worker que murió a mitad, con tope (ADR-026, S5-01).

    Cada vez que una tarea aparece atascada se suma a su contador, antes de
    tocarla: si el worker muere entre medias, la vuelta siguiente cuenta de
    más, nunca de menos. Hasta ``MAX_STALLED_REQUEUES`` se vuelve a encolar;
    después se da por fallida. Un fallo con una tarea no deja sin revisar las
    demás.
    """
    del timestamp
    manager = context.app.job_manager
    stalled = await manager.get_stalled_jobs(seconds_since_heartbeat=STALLED_AFTER_SECONDS)
    for job in stalled:
        log = _log.bind(job_id=job.id, task=job.task_name)
        try:
            row = await context.app.connector.execute_query_one_async(_COUNT_STALL, job_id=job.id)
            stalls = int(row["stalls"])
            if stalls <= MAX_STALLED_REQUEUES:
                await manager.retry_job(job)
                log.warning("tarea_atascada_reencolada", reencolados=stalls)
            else:
                await _give_up(context, job, log)
        except Exception as error:  # noqa: BLE001 - solo el tipo; la vuelta siguiente lo reintenta
            log.error("tarea_atascada_sin_resolver", error_type=type(error).__name__)  # noqa: TRY400


async def _give_up(context: procrastinate.JobContext, job: Job, log: Any) -> None:  # noqa: ANN401 - logger de structlog
    """La tarea ha llegado al tope: fallida, y su documento, si es una ingesta, también.

    El documento va antes que la tarea: si algo falla entre medias, la tarea
    sigue atascada y la vuelta siguiente lo repite (``record_failure`` solo
    cambia un documento pendiente).
    """
    log.error(
        "tarea_atascada_abandonada",
        motivo="tope_de_reencolados",
        reencolados=MAX_STALLED_REQUEUES,
    )
    if job.task_name == INGEST_DOCUMENT_TASK:
        await _fail_document(context, job, log)
    await context.app.job_manager.finish_job(job, Status.FAILED, delete_job=False)


async def _fail_document(context: procrastinate.JobContext, job: Job, log: Any) -> None:  # noqa: ANN401
    """El documento de una ingesta abandonada queda en ``failed`` con motivo interno."""
    try:
        tenant = TenantId(UUID(str(job.task_kwargs.get("tenant_id"))))
        document = SourceDocumentId(UUID(str(job.task_kwargs.get("document_id"))))
    except ValueError:
        # Una tarea sin cuenta no toca datos de negocio (ADR-026).
        return
    ingest: IngestDocument | None = context.additional_context.get(INGEST_CONTEXT_KEY)
    if ingest is None:
        msg = "El worker no tiene la ingesta configurada."
        raise InvalidJobError(msg)
    result = await ingest.record_failure(tenant, document, FailureReason.INTERNAL)
    log.info(
        "ingesta_abandonada",
        tenant_id=str(tenant),
        document_id=str(document),
        estado=None if result.status is None else result.status.value,
        motivo=None if result.failure is None else result.failure.value,
    )


async def beat(probe: DatabaseProbe, path: Path) -> bool:
    """Un latido: si la base de datos responde, toca el fichero. Devuelve si latió."""
    if not await probe.ping():
        _log.warning("latido_sin_base_de_datos")
        return False
    await asyncio.to_thread(path.touch)
    return True


async def heartbeat(
    probe: DatabaseProbe,
    path: Path = HEARTBEAT_FILE,
    interval: float = HEARTBEAT_INTERVAL_SECONDS,
    sleep: Callable[[float], Any] = asyncio.sleep,
) -> None:
    """Late mientras el bucle del worker esté vivo. Si el bucle se bloquea, deja de latir."""
    while True:
        await beat(probe, path)
        await sleep(interval)


def heartbeat_is_fresh(
    path: Path, *, now: float, max_age: float = HEARTBEAT_MAX_AGE_SECONDS
) -> bool:
    """Lo que comprueba el healthcheck: el fichero existe y es reciente."""
    try:
        return now - path.stat().st_mtime <= max_age
    except FileNotFoundError:
        return False


async def run_worker(
    app: procrastinate.App,
    ingest: IngestDocument,
    probe: DatabaseProbe,
    *,
    heartbeat_path: Path = HEARTBEAT_FILE,
    wait: bool = True,
    install_signal_handlers: bool = True,
    index: IndexHistoricalDocument | None = None,
    index_quote: IndexQuote | None = None,
    index_invoice: IndexInvoice | None = None,
    purge: PurgeExpiredConversations | None = None,
    expire: ExpireQuotes | None = None,
    purge_transcriptions: PurgeTranscriptions | None = None,
    sweep_photos: SweepOrphanPhotos | None = None,
    send_email: SendAccountEmail | None = None,
    purge_access: PurgeAccessData | None = None,
    purge_files: PurgeAccountFiles | None = None,
    check_newest_opus: CheckNewestOpus | None = None,
) -> None:
    """Procesa la cola hasta SIGTERM (o, con ``wait=False``, hasta vaciarla).

    Sin ``index``, ``index_quote`` o ``index_invoice``, sus tareas de indexado
    fallan: solo los omiten las pruebas que no aprueban documentos, ni envían
    presupuestos, ni emiten facturas.

    Con ``send_email``, otro worker atiende a la vez la cola «correo». Si uno de
    los dos se para, se para el otro y termina el proceso: Compose lo reinicia.
    """
    async with app.open_async():
        beating = asyncio.create_task(heartbeat(probe, heartbeat_path))
        queues = WORKER_QUEUES if send_email is None else WORKER_QUEUES + EMAIL_WORKER_QUEUES
        _log.info("worker_iniciado", colas=list(queues))
        general = app.run_worker_async(
            queues=list(WORKER_QUEUES),
            name="kapataz-worker",
            # Una tarea a la vez: el worker tiene una CPU y el OCR la ocupa
            # entera (docker-compose.yml). El reparto entre cuentas lo da la
            # prioridad de cada tarea (sql_queue.py).
            concurrency=1,
            wait=wait,
            additional_context={
                INGEST_CONTEXT_KEY: ingest,
                INDEX_CONTEXT_KEY: index,
                INDEX_QUOTE_CONTEXT_KEY: index_quote,
                INDEX_INVOICE_CONTEXT_KEY: index_invoice,
                RETENTION_CONTEXT_KEY: purge,
                EXPIRY_CONTEXT_KEY: expire,
                PURGE_TRANSCRIPTIONS_CONTEXT_KEY: purge_transcriptions,
                SWEEP_PHOTOS_CONTEXT_KEY: sweep_photos,
                PURGE_ACCESS_CONTEXT_KEY: purge_access,
                PURGE_FILES_CONTEXT_KEY: purge_files,
                CHECK_OPUS_CONTEXT_KEY: check_newest_opus,
            },
            install_signal_handlers=install_signal_handlers,
            delete_jobs="successful",
        )
        try:
            if send_email is None:
                await general
            else:
                emails = app.run_worker_async(
                    queues=list(EMAIL_WORKER_QUEUES),
                    name="kapataz-correo",
                    concurrency=1,
                    wait=wait,
                    additional_context={SEND_EMAIL_CONTEXT_KEY: send_email},
                    # SIGTERM lo recibe el general; al terminar él, se para este.
                    install_signal_handlers=False,
                    delete_jobs="successful",
                )
                await _run_together(general, emails, wait=wait)
        finally:
            beating.cancel()
            _log.info("worker_detenido")


async def _run_together(*workers: Coroutine[Any, Any, None], wait: bool) -> None:
    """Varios workers a la vez. Con ``wait``, en cuanto uno termina se paran los demás.

    Cancelar un worker de procrastinate no corta su tarea en curso: deja de
    coger otras y espera a que acabe.
    """
    tasks = [asyncio.create_task(worker) for worker in workers]
    try:
        await asyncio.wait(
            tasks, return_when=asyncio.FIRST_COMPLETED if wait else asyncio.ALL_COMPLETED
        )
    finally:
        for task in tasks:
            task.cancel()
        results = await asyncio.gather(*tasks, return_exceptions=True)
    for result in results:
        if isinstance(result, Exception):
            raise result


async def run_voice_worker(
    app: procrastinate.App,
    run: RunTranscription,
    sweep: SweepOrphanAudio,
    probe: DatabaseProbe,
    *,
    heartbeat_path: Path = VOICE_HEARTBEAT_FILE,
    wait: bool = True,
    install_signal_handlers: bool = True,
) -> None:
    """El worker de la voz, ``kapataz-voz``: solo la cola «transcripcion» (ADR-011, D1).

    Una tarea a la vez: Whisper ocupa toda la CPU del contenedor, y con dos
    a la vez cada una tardaría el doble (RNF-14). Late en su propio fichero.
    """
    async with app.open_async():
        beating = asyncio.create_task(heartbeat(probe, heartbeat_path))
        _log.info("worker_voz_iniciado", colas=list(VOICE_WORKER_QUEUES))
        try:
            await app.run_worker_async(
                queues=list(VOICE_WORKER_QUEUES),
                name="kapataz-voz",
                concurrency=1,
                wait=wait,
                additional_context={
                    TRANSCRIBE_CONTEXT_KEY: run,
                    SWEEP_AUDIO_CONTEXT_KEY: sweep,
                },
                install_signal_handlers=install_signal_handlers,
                delete_jobs="successful",
            )
        finally:
            beating.cancel()
            _log.info("worker_voz_detenido")
