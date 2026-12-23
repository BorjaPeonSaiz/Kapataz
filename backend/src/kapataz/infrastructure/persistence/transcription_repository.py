"""Transcripciones de la cuenta fijada (``transcriptions``, migración 0026, ADR-011).

Filtra por la cuenta de la unidad de trabajo y RLS lo vuelve a hacer. Las
lecturas para cambiar el estado bloquean la fila (``FOR UPDATE``): la consulta
de la SPA, la cancelación y el worker se ordenan entre sí. El worker de la voz
lee y guarda con ``get_for_run`` y ``save_run``, sin el texto ni
``delivered_at``: su rol, ``kapataz_voice``, no los tiene (migración 0027).

Índices: la clave primaria para las lecturas por id; ``uq_transcriptions_
active_user`` (parcial, en cola o en curso) para «una por usuario»; y
``(tenant_id, created_at)`` para el tope diario y la limpieza. El tope diario
se bloquea con ``pg_advisory_xact_lock`` sobre la cuenta que paga (S9-03).
"""

from datetime import datetime

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.speech.errors import TranscriptionInProgressError
from kapataz.domain.speech.ids import TranscriptionId
from kapataz.domain.speech.transcription import (
    ACTIVE_STATUSES,
    Transcription,
    TranscriptionFailure,
    TranscriptionStatus,
)
from kapataz.infrastructure.persistence.tables import TranscriptionRow
from kapataz.infrastructure.persistence.tenant_scope import TenantScope

_ACTIVE_USER_INDEX = "uq_transcriptions_active_user"
# Bloqueo consultivo del tope diario: se suelta al terminar la transacción.
_QUOTA_LOCK = text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))")
_ACTIVE = tuple(status.value for status in ACTIVE_STATUSES)
# Todas las columnas menos el texto: las que puede leer el worker de la voz.
_STATE_COLUMNS = (
    TranscriptionRow.id,
    TranscriptionRow.tenant_id,
    TranscriptionRow.user_id,
    TranscriptionRow.status,
    TranscriptionRow.duration_ms,
    TranscriptionRow.created_at,
    TranscriptionRow.failure,
    TranscriptionRow.finished_at,
    TranscriptionRow.delivered_at,
)


class SqlTranscriptionRepository:
    def __init__(self, session: AsyncSession, scope: TenantScope) -> None:
        self._session = session
        self._scope = scope

    async def add(self, transcription: Transcription) -> None:
        self._scope.check(transcription.tenant_id)
        self._session.add(
            TranscriptionRow(
                id=transcription.id,
                tenant_id=transcription.tenant_id,
                user_id=transcription.user_id,
                created_at=transcription.created_at,
                duration_ms=transcription.duration_ms,
                **_mutable_values(transcription),
            )
        )
        try:
            await self._session.flush()
        except IntegrityError as error:
            if _ACTIVE_USER_INDEX in str(error.orig):
                msg = "Ya hay una transcripción en curso."
                raise TranscriptionInProgressError(msg) from None
            raise

    async def get_for_update(self, transcription_id: TranscriptionId) -> Transcription | None:
        row = await self._session.scalar(
            select(TranscriptionRow)
            .where(
                TranscriptionRow.tenant_id == self._scope.tenant_id,
                TranscriptionRow.id == transcription_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return None if row is None else _to_domain(row)

    async def save(self, transcription: Transcription) -> None:
        self._scope.check(transcription.tenant_id)
        await self._session.execute(
            update(TranscriptionRow)
            .where(
                TranscriptionRow.tenant_id == self._scope.tenant_id,
                TranscriptionRow.id == transcription.id,
            )
            .values(**_mutable_values(transcription))
            .execution_options(synchronize_session=False)
        )

    async def get_for_run(self, transcription_id: TranscriptionId) -> Transcription | None:
        # Sin la columna del texto: kapataz_voice no tiene SELECT sobre ella (0027).
        row = (
            await self._session.execute(
                select(*_STATE_COLUMNS)
                .where(
                    TranscriptionRow.tenant_id == self._scope.tenant_id,
                    TranscriptionRow.id == transcription_id,
                )
                .with_for_update()
            )
        ).one_or_none()
        if row is None:
            return None
        return Transcription(
            id=TranscriptionId(row.id),
            tenant_id=TenantId(row.tenant_id),
            user_id=UserId(row.user_id),
            status=TranscriptionStatus(row.status),
            duration_ms=row.duration_ms,
            created_at=row.created_at,
            failure=None if row.failure is None else TranscriptionFailure(row.failure),
            finished_at=row.finished_at,
            delivered_at=row.delivered_at,
        )

    async def save_run(self, transcription: Transcription) -> None:
        self._scope.check(transcription.tenant_id)
        values = _mutable_values(transcription)
        del values["delivered_at"]
        await self._session.execute(
            update(TranscriptionRow)
            .where(
                TranscriptionRow.tenant_id == self._scope.tenant_id,
                TranscriptionRow.id == transcription.id,
                TranscriptionRow.status.in_(_ACTIVE),
            )
            .values(**values)
            .execution_options(synchronize_session=False)
        )

    async def active_for_user(self, user_id: UserId) -> tuple[Transcription, ...]:
        rows = await self._session.scalars(
            select(TranscriptionRow)
            .where(
                TranscriptionRow.tenant_id == self._scope.tenant_id,
                TranscriptionRow.user_id == user_id,
                TranscriptionRow.status.in_(_ACTIVE),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return tuple(_to_domain(row) for row in rows)

    async def lock_daily_quota(self, account_id: TenantId) -> None:
        await self._session.execute(_QUOTA_LOCK, {"key": f"kapataz.voice_quota:{account_id}"})

    async def audio_ms_since(self, since: datetime) -> int:
        total = await self._session.scalar(
            select(func.coalesce(func.sum(TranscriptionRow.duration_ms), 0)).where(
                TranscriptionRow.tenant_id == self._scope.tenant_id,
                TranscriptionRow.created_at >= since,
            )
        )
        return int(total or 0)

    async def fail_active_created_before(self, cutoff: datetime, at: datetime) -> int:
        result = await self._session.execute(
            update(TranscriptionRow)
            .where(
                TranscriptionRow.tenant_id == self._scope.tenant_id,
                TranscriptionRow.created_at <= cutoff,
                TranscriptionRow.status.in_(_ACTIVE),
            )
            .values(
                status=TranscriptionStatus.FAILED.value,
                failure=TranscriptionFailure.FAILED.value,
                finished_at=at,
            )
            .execution_options(synchronize_session=False)
        )
        return int(result.rowcount)  # type: ignore[attr-defined]

    async def clear_text_created_before(self, cutoff: datetime) -> int:
        result = await self._session.execute(
            update(TranscriptionRow)
            .where(
                TranscriptionRow.tenant_id == self._scope.tenant_id,
                TranscriptionRow.created_at <= cutoff,
                TranscriptionRow.text.is_not(None),
            )
            .values(text=None)
            .execution_options(synchronize_session=False)
        )
        return int(result.rowcount)  # type: ignore[attr-defined]

    async def delete_created_before(self, cutoff: datetime) -> int:
        result = await self._session.execute(
            delete(TranscriptionRow).where(
                TranscriptionRow.tenant_id == self._scope.tenant_id,
                TranscriptionRow.created_at < cutoff,
            )
        )
        return int(result.rowcount)  # type: ignore[attr-defined]


def _mutable_values(transcription: Transcription) -> dict[str, object]:
    return {
        "status": transcription.status.value,
        "text": transcription.text,
        "failure": None if transcription.failure is None else transcription.failure.value,
        "finished_at": transcription.finished_at,
        "delivered_at": transcription.delivered_at,
    }


def _to_domain(row: TranscriptionRow) -> Transcription:
    return Transcription(
        id=TranscriptionId(row.id),
        tenant_id=TenantId(row.tenant_id),
        user_id=UserId(row.user_id),
        status=TranscriptionStatus(row.status),
        duration_ms=row.duration_ms,
        created_at=row.created_at,
        text=row.text,
        failure=None if row.failure is None else TranscriptionFailure(row.failure),
        finished_at=row.finished_at,
        delivered_at=row.delivered_at,
    )
