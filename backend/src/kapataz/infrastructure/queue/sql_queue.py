"""Encolado transaccional de la ingesta y del indexado en la transacción de la app (procrastinate).

La app habla con PostgreSQL con asyncpg (SQLAlchemy) y procrastinate con
psycopg: el cliente de procrastinate no puede usar la conexión de la unidad
de trabajo. Para encolar en la misma transacción que crea el documento
(ADR-026) se llama directamente a la función de procrastinate que encola,
``procrastinate_defer_jobs_v2``, por la conexión de la unidad de trabajo. Es
la misma función que usa ``Task.defer`` (``procrastinate/sql/queries.sql``); si
una versión nueva de procrastinate la cambia, la prueba de la cola con un
worker real falla.

Reparto justo entre cuentas (ADR-026). Dos piezas de procrastinate:

- **Prioridad decreciente por cuenta:** cada tarea nueva toma como prioridad
  menos el número de tareas que la cuenta ya tiene pendientes o en curso. La
  primera de cada cuenta tiene prioridad 0, la segunda -1, y así. El worker
  coge antes la de mayor prioridad, así que las cuentas se turnan: si una
  cuenta encola cien PDF y otra uno, el de la otra pasa por delante de los
  noventa y nueve restantes en cuanto llega.
- **Un cerrojo por cuenta** (``lock``, modo ``mutex``): como mucho una tarea de
  cada cuenta en curso a la vez. Con varios procesos de worker, una cuenta no
  los ocupa todos. En modo ``mutex``, una tarea que espera su reintento no
  retiene el cerrojo, así que no frena las demás de su cuenta.

El recuento usa el índice de procrastinate sobre ``lock`` de las tareas
pendientes o en curso (``procrastinate_jobs_todo_doing_lock_idx_v1``).
"""

import json
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kapataz.application.ports.email import AccountEmailKind
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.ids import InvoiceId, QuoteId
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.speech.ids import TranscriptionId
from kapataz.infrastructure.persistence.tenant_scope import TenantScope

PROCRASTINATE_SCHEMA = "procrastinate"
INGESTION_QUEUE = "ingesta"
INGEST_DOCUMENT_TASK = "kapataz.ingest_document"
# Indexado de la búsqueda (ADR-007): trocea y vectoriza un documento aprobado.
# Comparte el cerrojo de la cuenta con la ingesta: dos tareas de una cuenta no
# corren a la vez, así que dos indexados del mismo documento tampoco.
INDEXING_QUEUE = "indexado"
INDEX_DOCUMENT_TASK = "kapataz.index_document"
# Lo mismo, con la última versión enviada de un presupuesto de la app.
INDEX_QUOTE_TASK = "kapataz.index_quote"
# Y con una factura emitida con la app (ADR-007, «Bloque 8»).
INDEX_INVOICE_TASK = "kapataz.index_invoice"

_DEFER = text(
    """
SELECT unnest(procrastinate.procrastinate_defer_jobs_v2(ARRAY[ROW(
    CAST(:queue AS varchar),
    CAST(:task AS varchar),
    -(SELECT count(*) FROM procrastinate.procrastinate_jobs j
       WHERE j.lock = CAST(:lock AS text) AND j.status IN ('todo', 'doing'))::integer,
    CAST(:lock AS text),
    NULL::text,
    CAST(:args AS jsonb),
    NULL::timestamptz,
    'mutex'::procrastinate.procrastinate_lock_mode
)::procrastinate.procrastinate_job_to_defer_v2]))
"""
)


def tenant_lock(tenant_id: TenantId) -> str:
    """Cerrojo de procrastinate de una cuenta: una tarea suya en curso a la vez."""
    return f"cuenta:{tenant_id}"


def ingestion_args(tenant_id: TenantId, document_id: SourceDocumentId) -> dict[str, str]:
    """Argumentos de la tarea: solo identificadores, nunca nombres ni contenido (ADR-015)."""
    return {"tenant_id": str(tenant_id), "document_id": str(document_id)}


def quote_indexing_args(tenant_id: TenantId, quote_id: QuoteId) -> dict[str, str]:
    """Argumentos del indexado de un presupuesto: solo identificadores (ADR-015)."""
    return {"tenant_id": str(tenant_id), "quote_id": str(quote_id)}


def invoice_indexing_args(tenant_id: TenantId, invoice_id: InvoiceId) -> dict[str, str]:
    """Argumentos del indexado de una factura: solo identificadores (ADR-015)."""
    return {"tenant_id": str(tenant_id), "invoice_id": str(invoice_id)}


class _SqlDocumentQueue:
    """Encola una tarea de un documento sobre la sesión de la unidad de trabajo."""

    queue: str
    task: str

    def __init__(self, session: AsyncSession, scope: TenantScope) -> None:
        self._session = session
        self._scope = scope

    async def enqueue(self, tenant_id: TenantId, document_id: SourceDocumentId) -> None:
        await self._defer(self.task, tenant_id, ingestion_args(tenant_id, document_id))

    async def _defer(self, task: str, tenant_id: TenantId, args: dict[str, str]) -> None:
        # Solo se encola trabajo de la cuenta fijada: la tarea la vuelve a fijar.
        self._scope.check(tenant_id)
        await self._session.execute(
            _DEFER,
            {
                "queue": self.queue,
                "task": task,
                "lock": tenant_lock(tenant_id),
                "args": json.dumps(args),
            },
        )


class SqlIngestionQueue(_SqlDocumentQueue):
    """``IngestionQueue``: lectura, clasificación y extracción de un PDF subido."""

    queue = INGESTION_QUEUE
    task = INGEST_DOCUMENT_TASK


class SqlIndexingQueue(_SqlDocumentQueue):
    """``IndexingQueue``: fragmentos y vectores de un documento, presupuesto o factura (ADR-007)."""

    queue = INDEXING_QUEUE
    task = INDEX_DOCUMENT_TASK

    async def enqueue_quote(self, tenant_id: TenantId, quote_id: QuoteId) -> None:
        await self._defer(INDEX_QUOTE_TASK, tenant_id, quote_indexing_args(tenant_id, quote_id))

    async def enqueue_invoice(self, tenant_id: TenantId, invoice_id: InvoiceId) -> None:
        await self._defer(
            INDEX_INVOICE_TASK, tenant_id, invoice_indexing_args(tenant_id, invoice_id)
        )


# Voz (ADR-011, ADR-026, «Precisiones del Bloque 9»): la cola la atiende solo
# kapataz-voz, de una en una. Sin cerrojo de la cuenta: no toca los datos de la
# ingesta ni espera a un PDF de la misma cuenta. El reparto lo dan los límites
# de la voz (una en curso por usuario, ritmo por minuto y tope diario).
TRANSCRIPTION_QUEUE = "transcripcion"
TRANSCRIBE_TASK = "kapataz.transcribe"

_DEFER_UNLOCKED = text(
    """
SELECT unnest(procrastinate.procrastinate_defer_jobs_v2(ARRAY[ROW(
    CAST(:queue AS varchar),
    CAST(:task AS varchar),
    0,
    NULL::text,
    NULL::text,
    CAST(:args AS jsonb),
    NULL::timestamptz,
    NULL::procrastinate.procrastinate_lock_mode
)::procrastinate.procrastinate_job_to_defer_v2]))
"""
)


def transcription_args(tenant_id: TenantId, transcription_id: TranscriptionId) -> dict[str, str]:
    """Argumentos de la tarea: solo identificadores; el audio espera en el tmpfs (ADR-015)."""
    return {"tenant_id": str(tenant_id), "transcription_id": str(transcription_id)}


class SqlTranscriptionQueue:
    """``TranscriptionQueue``: encola en la transacción de la unidad de trabajo."""

    def __init__(self, session: AsyncSession, scope: TenantScope) -> None:
        self._session = session
        self._scope = scope

    async def enqueue(self, tenant_id: TenantId, transcription_id: TranscriptionId) -> None:
        self._scope.check(tenant_id)
        await self._session.execute(
            _DEFER_UNLOCKED,
            {
                "queue": TRANSCRIPTION_QUEUE,
                "task": TRANSCRIBE_TASK,
                "args": json.dumps(transcription_args(tenant_id, transcription_id)),
            },
        )


# Emails de la cuenta (F-03, ADR-025). Sin cerrojo ni cuenta: se piden antes de
# saber cuál es, y la tarea solo lleva el identificador de la petición (P-13).
EMAIL_QUEUE = "correo"
SEND_EMAIL_TASK = "kapataz.send_account_email"


def account_email_args(kind: AccountEmailKind, reference: UUID) -> dict[str, str]:
    """Argumentos de la tarea: ni el email ni el token, que los pone el worker (ADR-015)."""
    return {"kind": kind.value, "reference": str(reference)}


class SqlAccountEmailQueue:
    """``AccountEmailQueue``: encola en la transacción de la unidad de trabajo."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def enqueue(self, kind: AccountEmailKind, reference: UUID) -> None:
        await self._session.execute(
            _DEFER_UNLOCKED,
            {
                "queue": EMAIL_QUEUE,
                "task": SEND_EMAIL_TASK,
                "args": json.dumps(account_email_args(kind, reference)),
            },
        )
