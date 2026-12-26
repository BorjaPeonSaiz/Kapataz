"""El proceso aislado del PDF y Tesseract no dejan procesos vivos detrás (S4-06, SL-01, T-42).

Si un PDF explota PDFium o pdfminer, el código del atacante corre con el uid
del worker. Sin más, podría crear un proceso que sobreviviera al ``kill`` del
padre y esperar a que apareciera otro proceso del mismo uid y volcable (el
healthcheck, con el entorno del contenedor) para leer su
``/proc/<pid>/environ``. Dos barreras:

- el proceso aislado fija ``RLIMIT_NPROC`` a 0 antes de importar los lectores,
  y Tesseract se lanza con el mismo límite: no pueden crear procesos ni hilos
  (y los dos, con la memoria limitada, S9b-15);
- los dos van en un grupo propio, y al agotar el tiempo se mata el grupo.

El límite de procesos solo se comprueba en Linux y sin root (root no está
sujeto a ``RLIMIT_NPROC``): en el CI y en la imagen, con el uid 10001. Lo del
grupo, en Linux con cualquier usuario.
"""

import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from kapataz.application.ports.pdf import PdfLimits, PdfRejectedError, PdfRejectionReason
from kapataz.infrastructure.pdf import untrusted_process
from kapataz.infrastructure.pdf.pdfplumber_reader import PdfPlumberReader
from tests import pdf_support

pytestmark = [pytest.mark.req("RF-IN-01"), pytest.mark.owasp("A05")]

linux = pytest.mark.skipif(
    sys.platform != "linux", reason="Solo en Linux: grupos de procesos y /proc."
)
linux_without_root = pytest.mark.skipif(
    sys.platform != "linux" or os.getuid() == 0,
    reason="Solo en Linux y sin root: root no está sujeto a RLIMIT_NPROC.",
)

# Intenta crear un proceso, un hilo y un subproceso, y dice qué ha podido.
_TRY_CHILDREN = """
import json, os, subprocess, sys, threading
result = {}
try:
    pid = os.fork()
except OSError as error:
    result["fork"] = type(error).__name__
else:
    if pid == 0:
        os._exit(0)
    os.waitpid(pid, 0)
    result["fork"] = "creado"
try:
    threading.Thread(target=lambda: None).start()
except RuntimeError:
    result["hilo"] = "RuntimeError"
else:
    result["hilo"] = "creado"
try:
    subprocess.run([sys.executable, "-c", "pass"], check=True)
except OSError as error:
    result["subproceso"] = type(error).__name__
else:
    result["subproceso"] = "creado"
"""

# El proceso aislado de verdad (``sandbox.main``), con ``run`` cambiado por una
# función que mira los límites y lo que se ha importado ya, e intenta crear
# procesos. Así se comprueba el orden: los límites van antes que los lectores.
_SANDBOX_WITH_PROBE = (
    "import json, resource, sys\n"
    "from kapataz.infrastructure.pdf import sandbox\n"
    "def probe(operation, data, limits, pages, sizes):\n"
    + "\n".join("    " + line for line in _TRY_CHILDREN.strip().splitlines())
    + "\n"
    "    result['nproc'] = list(resource.getrlimit(resource.RLIMIT_NPROC))\n"
    "    result['lectores_importados'] = [\n"
    "        name for name in ('pdfplumber', 'pdfminer', 'pypdfium2') if name in sys.modules\n"
    "    ]\n"
    "    return json.dumps(result)\n"
    "sandbox.run = probe\n"
    "sys.argv = ['sandbox', 'text', sys.argv[1]]\n"
    "sandbox.main()\n"
)

_DENIED = {"fork": "BlockingIOError", "hilo": "RuntimeError", "subproceso": "BlockingIOError"}


@linux_without_root
def test_el_proceso_aislado_no_puede_crear_procesos_ni_hilos():
    request = json.dumps({"limits": {"max_memory_bytes": 512 * 2**20, "cpu_seconds": 30}})
    result = subprocess.run(  # noqa: S603 - el intérprete de las pruebas, sin shell
        [sys.executable, "-I", "-c", _SANDBOX_WITH_PROBE, request],
        input=b"%PDF-1.7\n",
        capture_output=True,
        env={"PATH": os.environ.get("PATH", "")},
        timeout=60,
        check=True,
    )
    probe = json.loads(result.stdout)

    assert probe["nproc"] == [0, 0]
    assert probe["lectores_importados"] == []
    assert {name: probe[name] for name in _DENIED} == _DENIED


@linux_without_root
def test_tesseract_se_lanza_sin_poder_crear_procesos_ni_hilos():
    script = "import json\n" + _TRY_CHILDREN + "print(json.dumps(result))\n"
    command = untrusted_process.confined(
        [sys.executable, "-I", "-c", script], max_memory_bytes=512 * 2**20
    )
    result = subprocess.run(  # noqa: S603 - el intérprete de las pruebas, sin shell
        command,
        capture_output=True,
        env={"PATH": os.environ.get("PATH", "")},
        timeout=60,
        check=True,
    )

    assert json.loads(result.stdout) == _DENIED


@linux
@pytest.mark.req("RF-IN-03")
def test_tesseract_se_lanza_con_la_memoria_limitada():
    script = "import resource\nprint(*resource.getrlimit(resource.RLIMIT_AS))\n"
    command = untrusted_process.confined(
        [sys.executable, "-I", "-c", script], max_memory_bytes=300 * 2**20
    )
    result = subprocess.run(  # noqa: S603 - el intérprete de las pruebas, sin shell
        command, capture_output=True, text=True, timeout=60, check=True
    )

    assert result.stdout.split() == [str(300 * 2**20)] * 2


# Hace de proceso aislado comprometido: crea un hijo que sobrevive a su padre,
# deja su pid en el fichero que recibe y espera.
_FORKER = """
import os, sys, time
pid = os.fork()
if pid == 0:
    time.sleep(120)
    os._exit(0)
with open(sys.argv[1] + ".tmp", "w") as out:
    out.write(str(pid))
os.replace(sys.argv[1] + ".tmp", sys.argv[1])
time.sleep(120)
"""


def _wait_for_pid(path: Path) -> int:
    deadline = time.monotonic() + 10
    while not path.exists():
        assert time.monotonic() < deadline, "El proceso no ha dejado su pid."
        time.sleep(0.05)
    return int(path.read_text())


def _alive(pid: int) -> bool:
    """Vivo y no zombi (un zombi ya no ejecuta nada; en Docker puede no recogerlo nadie)."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return False
    return stat.rpartition(")")[2].split()[0] not in {"Z", "X"}


def _kill(pid: int) -> None:
    if sys.platform != "win32":
        os.kill(pid, signal.SIGKILL)


def _dead_within(pid: int, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while _alive(pid):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


@linux
def test_sin_grupo_el_hijo_sobrevive_al_kill_del_padre(tmp_path):
    # Comprueba que la prueba de abajo detecta el problema: matar solo el
    # proceso deja vivo a su hijo.
    pid_file = tmp_path / "nieto.pid"
    process = subprocess.Popen(  # noqa: S603 - el intérprete de las pruebas, sin shell
        [sys.executable, "-c", _FORKER, str(pid_file)]
    )
    grandchild = _wait_for_pid(pid_file)
    try:
        process.kill()
        process.wait(timeout=10)
        assert not _dead_within(grandchild, 1.0)
    finally:
        _kill(grandchild)


@linux
def test_al_agotar_el_tiempo_no_queda_vivo_ningun_descendiente(tmp_path, monkeypatch):
    pid_file = tmp_path / "nieto.pid"
    original = asyncio.create_subprocess_exec
    captured: dict[str, object] = {}

    async def compromised(*_args: object, **kwargs: object) -> object:
        # El lanzamiento real (sesión nueva, entorno mínimo), pero el
        # programa es el proceso comprometido.
        captured.update(kwargs)
        return await original(sys.executable, "-c", _FORKER, str(pid_file), **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(asyncio, "create_subprocess_exec", compromised)
    reader = PdfPlumberReader(PdfLimits(read_timeout_seconds=3.0))
    with pytest.raises(PdfRejectedError) as raised:
        asyncio.run(reader.read_text(pdf_support.text_pdf([pdf_support.INVOICE_LINES])))
    grandchild = _wait_for_pid(pid_file)

    assert raised.value.reason is PdfRejectionReason.TOO_COMPLEX
    assert captured["start_new_session"] is True
    try:
        assert _dead_within(grandchild, 5.0)
    finally:
        if _alive(grandchild):
            _kill(grandchild)


@pytest.mark.skipif(sys.platform == "win32", reason="En Windows no hay grupos de procesos.")
def test_fuera_de_windows_se_lanza_en_un_grupo_propio(monkeypatch):
    captured: dict[str, object] = {}
    original = asyncio.create_subprocess_exec

    async def spy(*args: object, **kwargs: object) -> object:
        captured.update(kwargs)
        return await original(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spy)
    asyncio.run(PdfPlumberReader().read_text(pdf_support.text_pdf([pdf_support.INVOICE_LINES])))

    assert captured["start_new_session"] is True


@pytest.mark.skipif(sys.platform != "win32", reason="Solo en Windows.")
def test_en_windows_se_lanza_como_antes():
    assert untrusted_process.NEW_SESSION is False
    command = ["tesseract", "stdin"]
    assert untrusted_process.confined(command, max_memory_bytes=1) == command
