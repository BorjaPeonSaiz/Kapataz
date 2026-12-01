"""El worker no es volcable: su entorno y su memoria no los lee otro proceso con su uid (S4-06).

El proceso aislado que abre los PDF no confiables (``infrastructure/pdf/sandbox.py``)
y Tesseract corren con el mismo uid que el worker. No heredan su entorno, pero
en Linux podrían leer ``/proc/<pid del worker>/environ``, con la clave de la
API de Claude, ``SECRET_KEY``, ``DATABASE_URL`` y ``SMTP_PASSWORD``, o su
memoria.

``prctl(PR_SET_DUMPABLE, 0)`` hace al worker «no volcable»: el núcleo pone sus
ficheros de ``/proc`` a nombre de root y solo deja leer ``environ``, ``mem`` o
``maps``, o engancharse con ptrace, a quien tenga ``CAP_SYS_PTRACE``, que el
contenedor no tiene (``cap_drop: ALL``). También desactiva sus volcados de
memoria. Los hijos lo pierden al hacer ``execve``: el proceso aislado sigue
siendo volcable, y no importa, porque no tiene secretos.

Solo protege a este proceso. Cualquier otro proceso del mismo uid que lleve
el entorno del contenedor es volcable y su ``environ`` se puede leer: el
healthcheck del worker (``docker-compose.yml``, un ``docker exec`` cada 30 s)
y cualquier ``docker exec`` de un operador. Que el código de un PDF hostil no
pueda quedarse esperando a uno de ellos lo da ``infrastructure/pdf/untrusted_process.py``
(sin procesos ni hilos nuevos y el grupo muerto al agotar el tiempo). Mientras
el proceso aislado o Tesseract están vivos (hasta su tiempo máximo), sí
pueden leer el entorno de uno de esos procesos si coincide en el tiempo.

Es la parte barata de S4-06. Que el proceso aislado corra con otro uid o en
otro contenedor queda para el Bloque 12 (``docs/pendientes.md``).
"""

import ctypes
import os
import sys

PR_GET_DUMPABLE = 3
PR_SET_DUMPABLE = 4


def make_process_non_dumpable() -> bool:
    """Marca el proceso actual como no volcable. Devuelve si lo ha hecho.

    Fuera de Linux no hace nada y devuelve ``False``. En Linux, si el núcleo
    lo rechaza, lanza ``OSError``: el worker no arranca sin esta protección.
    """
    # Las dos ramas dentro del mismo if de plataforma: mypy no marca como
    # inalcanzable la que no es de la plataforma en la que se ejecuta.
    if sys.platform == "linux":
        libc = ctypes.CDLL(None, use_errno=True)
        if int(libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0)) != 0:
            errno = ctypes.get_errno()
            raise OSError(errno, f"prctl(PR_SET_DUMPABLE, 0): {os.strerror(errno)}")
        if int(libc.prctl(PR_GET_DUMPABLE, 0, 0, 0, 0)) != 0:
            msg = "prctl(PR_SET_DUMPABLE, 0) no ha surtido efecto."
            raise OSError(msg)
        non_dumpable = True
    else:
        non_dumpable = False
    return non_dumpable
