"""Proceso worker: ``python -m kapataz.worker`` (ADR-026).

Procesa la cola de procrastinate (la ingesta de documentos) hasta recibir
SIGTERM o SIGINT, que procrastinate atiende terminando la tarea en curso. Late
en ``/tmp/kapataz-worker.heartbeat`` mientras la base de datos responde: es lo
que comprueba el healthcheck de Compose.
"""

import asyncio

from kapataz.bootstrap import run_worker_process
from kapataz.infrastructure.logging.setup import configure_logging
from kapataz.infrastructure.settings import Settings


def main() -> None:
    configure_logging()
    asyncio.run(run_worker_process(Settings()))


if __name__ == "__main__":
    main()
