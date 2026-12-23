"""Lanzar ``sandbox.py`` y leer su respuesta: lo común del lector de PDF y del conversor de fotos.

Cada llamada es un proceso nuevo con un entorno mínimo (no hereda los
secretos de la app), en un grupo propio que se mata entero al agotar el tiempo
o al cancelar (``untrusted_process.py``). El contenido entra por la entrada
estándar y la respuesta sale en JSON por la salida estándar.
"""

import asyncio
import json
import math
import os
import sys
from typing import Any

from kapataz.infrastructure.pdf.untrusted_process import NEW_SESSION, kill_process_group

SANDBOX_MODULE = "kapataz.infrastructure.pdf.sandbox"
# Entorno mínimo del proceso aislado: no hereda los secretos de la app (clave
# de la API de Claude, de sesión...). SYSTEMROOT lo necesita Python en Windows.
_INHERITED_ENV = ("PATH", "SYSTEMROOT", "LANG", "LC_ALL")


class SandboxTimeoutError(Exception):
    """Se agotó el tiempo de reloj: el proceso y su grupo ya están muertos."""


class SandboxCrashedError(Exception):
    """El proceso terminó sin respuesta: muerto por sus límites o por el sistema."""


class SandboxOutputError(Exception):
    """La respuesta no es un objeto JSON."""


async def run_sandbox(
    operation: str,
    data: bytes,
    limits: dict[str, Any],
    limit_seconds: float,
    **request: object,
) -> dict[str, Any]:
    """Respuesta de la operación: el resultado o ``{"rejected": motivo}``.

    ``limits`` llega al proceso con ``cpu_seconds``, tope de respaldo del
    tiempo de reloj, que es el que manda. ``request`` añade datos a la
    petición (las páginas que rasterizar, las longitudes de las fotos).
    """
    payload = json.dumps(
        {"limits": {**limits, "cpu_seconds": math.ceil(limit_seconds) + 1}, **request}
    )
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-m",
        SANDBOX_MODULE,
        operation,
        payload,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env={name: os.environ[name] for name in _INHERITED_ENV if name in os.environ},
        start_new_session=NEW_SESSION,
    )
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(data), limit_seconds)
    except TimeoutError:
        await kill_process_group(process)
        raise SandboxTimeoutError from None
    except BaseException:
        # Cancelación de la tarea: ni el proceso ni nada de su grupo se
        # quedan huérfanos.
        await kill_process_group(process)
        raise
    if process.returncode != 0 or not stdout:
        raise SandboxCrashedError
    try:
        result = json.loads(stdout)
    except ValueError:
        raise SandboxOutputError from None
    if not isinstance(result, dict):
        raise SandboxOutputError
    return result
