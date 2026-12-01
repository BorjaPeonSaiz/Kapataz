"""Proceso worker: ``python -m kapataz.worker`` (ADR-026).

Procesa la cola de procrastinate (la ingesta de documentos) hasta recibir
SIGTERM o SIGINT, que procrastinate atiende terminando la tarea en curso. Late
en ``/tmp/kapataz-worker.heartbeat`` mientras la base de datos responde: es lo
que comprueba el healthcheck de Compose.

Lo primero que hace es marcarse como no volcable (S4-06): lanza el proceso
aislado que abre los PDF no confiables, con su mismo uid, y ese proceso no
debe poder leer su entorno ni su memoria por ``/proc``.
"""

import asyncio

import structlog

from kapataz.bootstrap import run_worker_process
from kapataz.infrastructure.logging.setup import configure_logging
from kapataz.infrastructure.security.process_hardening import make_process_non_dumpable
from kapataz.infrastructure.settings import Settings


def main() -> None:
    non_dumpable = make_process_non_dumpable()
    configure_logging()
    structlog.get_logger("kapataz.worker").info("worker_arranca", no_volcable=non_dumpable)
    asyncio.run(run_worker_process(Settings()))


if __name__ == "__main__":
    main()
