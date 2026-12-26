"""Procesos que abren contenido no confiable: sin hijos, con la memoria limitada y en
un grupo propio (S4-06, S9b-15, T-42).

El proceso aislado de los PDF (``sandbox.py``) y Tesseract leen documentos
hostiles. Si un PDF o una imagen explotan PDFium, pdfminer o Tesseract, el
código del atacante corre con el uid del worker. Para que no pueda dejar
nada vivo detrás:

- **Sin procesos nuevos.** ``RLIMIT_NPROC`` a 0: el núcleo rechaza cualquier
  ``fork``, ``clone`` o hilo nuevo del proceso (en Linux el límite cuenta los
  procesos y los hilos del uid, y con 0 ninguno cabe). El proceso aislado lo
  fija él mismo antes de importar los lectores; Tesseract, a través de
  ``confined``. Con ``OMP_THREAD_LIMIT=1``, OpenMP no crea hilos.
- **Memoria limitada** (``RLIMIT_AS``), fijada igual: una imagen hostil no
  puede agotar la del worker.
- **Grupo propio.** El proceso se lanza en una sesión nueva
  (``start_new_session``) y, al agotar el tiempo o al cancelar, se mata el
  grupo entero con ``killpg``, no solo el proceso. Es la segunda barrera, por
  si algo escapara al límite anterior.

Lo que no cierra: el proceso sigue corriendo con el uid del worker y puede
leer el ``/proc/<pid>/environ`` de cualquier otro proceso volcable de ese uid
que ya exista mientras dura (``docs/pendientes.md``, S4-06, Bloque 12).

Root no está sujeto a ``RLIMIT_NPROC``: el contenedor corre con el uid 10001.
En Windows no hay ni límite de procesos ni grupos: se mata el proceso, como
antes.
"""

import asyncio
import contextlib
import os
import signal
import sys
from collections.abc import Sequence
from typing import Final

# start_new_session solo tiene efecto fuera de Windows.
NEW_SESSION: Final = sys.platform != "win32"

# Trampolín sin dependencias: fija los límites y se sustituye por el programa
# (execve conserva los límites). No se usa ``preexec_fn``: el worker tiene
# hilos (spaCy y Argon2 en ``to_thread``) y Python avisa de que entre fork y
# exec puede bloquearse.
_EXEC_CONFINED: Final = (
    "import os, resource, sys\n"
    "resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))\n"
    "resource.setrlimit(resource.RLIMIT_AS, (int(sys.argv[1]),) * 2)\n"
    "os.execv(sys.argv[2], sys.argv[2:])\n"
)


def confined(argv: Sequence[str], *, max_memory_bytes: int) -> list[str]:
    """La orden ``argv`` sin procesos ni hilos nuevos y con la memoria virtual limitada.

    En Unix la lanza un intérprete aislado (``-I``) que fija ``RLIMIT_NPROC``
    a 0 y ``RLIMIT_AS``, y hace ``execv`` del programa; ``argv[0]`` tiene que
    ser una ruta absoluta. En Windows la deja como está.
    """
    if sys.platform != "win32":
        command = [sys.executable, "-I", "-c", _EXEC_CONFINED, str(max_memory_bytes), *argv]
    else:
        command = list(argv)
    return command


async def kill_process_group(process: asyncio.subprocess.Process) -> None:
    """Mata el proceso y todo su grupo (lanzado con ``NEW_SESSION``) y espera al proceso."""
    if sys.platform != "win32":
        # El grupo lleva el pid del proceso. Aunque el proceso ya haya
        # terminado, mientras quede alguien en el grupo el núcleo no reutiliza
        # ese número; si no queda nadie, killpg da ESRCH.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
    else:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
    await process.wait()
