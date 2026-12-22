"""Proceso del worker de la voz: ``python -m kapataz.voice_worker`` (``kapataz-voz``, ADR-011).

Solo atiende la cola «transcripcion», de una tarea en una (D1), hasta recibir
SIGTERM o SIGINT. Late en ``/tmp/kapataz-voz.heartbeat`` mientras la base de
datos responde. Se marca como no volcable, como el worker general: tiene el
audio de los usuarios en memoria.
"""

import asyncio

import structlog

from kapataz.bootstrap import run_voice_worker_process
from kapataz.infrastructure.logging.setup import configure_logging
from kapataz.infrastructure.security.process_hardening import make_process_non_dumpable
from kapataz.infrastructure.settings import VoiceWorkerSettings


def main() -> None:
    non_dumpable = make_process_non_dumpable()
    configure_logging()
    structlog.get_logger("kapataz.voice_worker").info(
        "worker_voz_arranca", no_volcable=non_dumpable
    )
    asyncio.run(run_voice_worker_process(VoiceWorkerSettings()))


if __name__ == "__main__":
    main()
