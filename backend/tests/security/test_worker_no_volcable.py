"""El proceso aislado del PDF no lee el entorno del worker por /proc (S4-06, T-42).

El proceso aislado corre con el mismo uid que el worker y no hereda su entorno
(``test_el_proceso_aislado_no_hereda_secretos``). Sin más, en Linux aún podría
leer ``/proc/<pid del padre>/environ``. El worker se marca como no volcable
(``prctl(PR_SET_DUMPABLE, 0)``) y esa lectura se deniega.

La prueba de /proc solo tiene sentido en Linux y sin root (root tiene
``CAP_SYS_PTRACE`` y lo lee todo): corre en el CI y dentro de la imagen
(job «imagen»), con el uid 10001 y ``cap_drop: ALL``.
"""

import os
import subprocess
import sys

import pytest

from kapataz import worker
from kapataz.infrastructure.security.process_hardening import make_process_non_dumpable

pytestmark = [pytest.mark.req("RF-IN-01"), pytest.mark.owasp("A05")]

MARKER = "KAPATAZ_PRUEBA_SECRETO"
MARKER_VALUE = "valor-que-el-hijo-no-debe-leer"

# El padre hace de worker: se marca (o no) como no volcable y lanza un hijo con
# el entorno vacío, como el proceso aislado, que intenta leer el del padre.
_PARENT = """
import subprocess, sys
from kapataz.infrastructure.security.process_hardening import make_process_non_dumpable
if sys.argv[1] == "endurecido":
    assert make_process_non_dumpable()
child = (
    "import os\\n"
    "try:\\n"
    "    data = open('/proc/%d/environ' % os.getppid(), 'rb').read()\\n"
    "except PermissionError:\\n"
    "    print('denegado')\\n"
    "else:\\n"
    "    print('leido' if b'" + sys.argv[2] + "=' in data else 'sin-marca')\\n"
)
result = subprocess.run([sys.executable, "-c", child], env={}, capture_output=True, text=True)
print(result.stdout.strip() or result.stderr.strip())
"""

linux_without_root = pytest.mark.skipif(
    sys.platform != "linux" or os.geteuid() == 0,
    reason="Solo en Linux y sin root: /proc y PR_SET_DUMPABLE.",
)


def _child_reads_parent_environ(mode: str) -> str:
    env = {**os.environ, MARKER: MARKER_VALUE}
    result = subprocess.run(  # noqa: S603 - el intérprete de las pruebas, sin shell
        [sys.executable, "-c", _PARENT, mode, MARKER],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return result.stdout.strip()


@linux_without_root
def test_sin_endurecer_el_hijo_lee_el_entorno_del_padre():
    # Comprueba que la prueba de abajo detecta la fuga: sin prctl, se lee.
    assert _child_reads_parent_environ("normal") == "leido"


@linux_without_root
def test_el_worker_no_volcable_no_deja_leer_su_entorno_al_hijo():
    assert _child_reads_parent_environ("endurecido") == "denegado"


@pytest.mark.skipif(sys.platform == "linux", reason="Fuera de Linux no hay prctl.")
def test_fuera_de_linux_no_hace_nada():
    assert make_process_non_dumpable() is False


class _StopError(Exception):
    pass


def test_el_worker_se_marca_no_volcable_antes_de_leer_la_configuracion(monkeypatch):
    calls: list[str] = []

    def harden() -> bool:
        calls.append("no_volcable")
        return True

    def settings() -> None:
        calls.append("settings")
        raise _StopError

    monkeypatch.setattr(worker, "make_process_non_dumpable", harden)
    monkeypatch.setattr(worker, "configure_logging", lambda: calls.append("logging"))
    monkeypatch.setattr(worker, "Settings", settings)
    with pytest.raises(_StopError):
        worker.main()
    assert calls == ["no_volcable", "logging", "settings"]
