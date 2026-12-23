"""Limpieza de las transcripciones y del audio (RF-VO-03, ADR-026, «Precisiones del Bloque 9»).

Dos tareas periódicas:

- ``PurgeTranscriptions`` (cola «mantenimiento», worker general, cada pocos
  minutos), cuenta por cuenta y con cada cuenta fijada en su transacción:
  1. da por fallidas las que siguen en cola o en curso pasados 15 minutos
     (un worker que murió a mitad): ya no se podrían entregar;
  2. borra el texto no recogido de las creadas hace más de 15 minutos;
  3. borra las filas de antes de ayer: solo sirven para el tope diario (D7).
- ``SweepOrphanAudio`` (cola «transcripcion», ``kapataz-voz``, el único que ve el
  tmpfs): borra el audio de hace más de 15 minutos que dejó un contenedor
  que murió a mitad (D3).

Las horas salen del ``Clock`` (ADR-001). Los resultados son solo números.
"""

from dataclasses import dataclass
from datetime import timedelta

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.speech import AudioStore
from kapataz.domain.accounts.model import TenantId, demo_tenant_id
from kapataz.domain.clock import Clock
from kapataz.domain.speech.quota import voice_day_start
from kapataz.domain.speech.transcription import TEXT_LIFETIME


@dataclass(frozen=True, slots=True)
class PurgedTranscriptions:
    failed: int
    cleared: int
    deleted: int

    @property
    def any(self) -> bool:
        return bool(self.failed or self.cleared or self.deleted)


class PurgeTranscriptions:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def accounts(self) -> tuple[TenantId, ...]:
        """Las cuentas con usuarios y sus espacios de demostración, donde también se dicta."""
        async with self._uow_factory() as uow:
            accounts = await uow.accounts.tenant_ids_with_users()
        return tuple(
            tenant for account in accounts for tenant in (account, demo_tenant_id(account))
        )

    async def execute(self, tenant_id: TenantId) -> PurgedTranscriptions:
        now = self._clock.now()
        expired = now - TEXT_LIFETIME
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            failed = await uow.transcriptions.fail_active_created_before(expired, now)
            cleared = await uow.transcriptions.clear_text_created_before(expired)
            deleted = await uow.transcriptions.delete_created_before(
                voice_day_start(now) - timedelta(days=1)
            )
            await uow.commit()
        return PurgedTranscriptions(failed, cleared, deleted)


class SweepOrphanAudio:
    def __init__(self, audio_store: AudioStore, clock: Clock) -> None:
        self._audio = audio_store
        self._clock = clock

    async def execute(self) -> int:
        """Cuántos ficheros de audio se han borrado."""
        return await self._audio.sweep(self._clock.now() - TEXT_LIFETIME)
