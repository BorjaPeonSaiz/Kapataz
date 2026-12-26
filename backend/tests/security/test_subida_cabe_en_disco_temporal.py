"""La subida más grande que se anuncia cabe en el disco temporal de la api (S4-01, ADR-010).

Tres cifras que van juntas:

- el cuerpo de una subida (``MAX_UPLOAD_BODY_BYTES``), que cabe en el
  ``client_max_body_size`` del nginx (ADR-014);
- las subidas que leen el cuerpo a la vez (``MAX_CONCURRENT_UPLOADS``), con el
  resto esperando su turno sin leer nada;
- el tmpfs de ``TMPDIR`` del servicio ``kapataz`` en docker-compose.yml, donde
  el parser multipart de Starlette deja cada fichero de más de 1 MiB.

Sin Docker: se lee la configuración y se mide lo que ocupa en TMPDIR la
subida más grande, con un TMPDIR propio de la prueba. Cómo se reparten los
huecos (sesión, cuenta, espera) está en test_huecos_de_subida.py.
"""

import re
import tempfile
from pathlib import Path
from typing import Any, ClassVar

import pytest
import starlette.formparsers

from kapataz.api.middleware import BodySizeLimitMiddleware, UploadSlotsMiddleware
from kapataz.api.routers.documents import (
    MAX_CONCURRENT_UPLOADS,
    MAX_CONCURRENT_UPLOADS_PER_ACCOUNT,
    MAX_PHOTOS_BODY_BYTES,
    MAX_UPLOAD_BODY_BYTES,
    PHOTOS_UPLOAD_PATH,
    UPLOAD_PATH,
    UPLOAD_SLOT_WAIT_SECONDS,
)
from kapataz.application.use_cases.documents.import_documents import (
    MAX_FILES_PER_UPLOAD,
    MAX_PDF_BYTES,
)
from tests.documents_api_support import log_in, pdf_bytes
from tests.support import harness

ROOT = Path(__file__).resolve().parents[3]
COMPOSE = ROOT / "docker-compose.yml"
NGINX_CONFS = (
    ROOT / "deploy" / "local-tls" / "kapataz.conf",
    ROOT / "docs" / "operacion" / "despliegue.md",
)
_UNITS = {"k": 1024, "m": 1024**2, "g": 1024**3}
EMAIL = "subida-maxima@example.com"


def _size(text: str) -> int:
    number, unit = re.fullmatch(r"(\d+)([kmg])", text).groups()  # type: ignore[union-attr]
    return int(number) * _UNITS[unit]


def _api_service() -> str:
    compose = COMPOSE.read_text(encoding="utf-8")
    return compose.split("\n  kapataz:\n", 1)[1].split("\n  kapataz-worker:", 1)[0]


def _api_tmpdir() -> tuple[str, int]:
    """El TMPDIR del servicio kapataz y el tamaño del tmpfs montado ahí."""
    service = _api_service()
    [tmpdir] = re.findall(r"^\s+TMPDIR: (\S+)$", service, flags=re.MULTILINE)
    mounts = dict(re.findall(r"^\s+- (/\S+?):size=(\d+[kmg])\b", service, flags=re.MULTILINE))
    assert tmpdir in mounts, f"TMPDIR={tmpdir} no es un tmpfs del servicio kapataz"
    return tmpdir, _size(mounts[tmpdir])


@pytest.mark.req("RF-IN-01")
@pytest.mark.owasp("LLM10")
def test_las_subidas_simultaneas_caben_en_el_tmpfs_de_tmpdir():
    _, size = _api_tmpdir()

    assert size >= MAX_CONCURRENT_UPLOADS * MAX_UPLOAD_BODY_BYTES


@pytest.mark.req("RF-IN-01")
def test_el_cuerpo_de_la_subida_cabe_en_el_limite_del_nginx():
    limits: set[int] = set()
    for conf in NGINX_CONFS:
        found = re.findall(r"client_max_body_size (\d+[kmg]);", conf.read_text(encoding="utf-8"))
        assert found, f"{conf.name} no fija client_max_body_size"
        limits.update(_size(value) for value in found)

    [nginx] = limits
    assert MAX_FILES_PER_UPLOAD * MAX_PDF_BYTES < MAX_UPLOAD_BODY_BYTES <= nginx


@pytest.mark.req("RF-IN-01")
@pytest.mark.owasp("LLM10")
def test_la_app_limita_las_subidas_simultaneas():
    with harness() as h:
        # Starlette tipa cada capa como una fábrica genérica; aquí se comparan las clases.
        middleware: list[Any] = list(h.app.user_middleware)
        stack = [m.cls for m in middleware]
        [limit] = [m for m in middleware if m.cls is BodySizeLimitMiddleware]
        # Hay otro para la subida de audio (S9-07, en tests/e2e_api/test_voz_api.py).
        [slots] = [
            m
            for m in middleware
            if m.cls is UploadSlotsMiddleware and m.kwargs["path"] == UPLOAD_PATH
        ]

    assert limit.kwargs["limits"][UPLOAD_PATH] == MAX_UPLOAD_BODY_BYTES
    # Las fotos (ADR-010): un cuerpo que no pasa del de los PDF y los mismos
    # huecos, así que el tmpfs de TMPDIR sigue bastando.
    assert limit.kwargs["limits"][PHOTOS_UPLOAD_PATH] == MAX_PHOTOS_BODY_BYTES
    assert MAX_PHOTOS_BODY_BYTES <= MAX_UPLOAD_BODY_BYTES
    assert PHOTOS_UPLOAD_PATH in slots.kwargs["extra_paths"]
    assert slots.kwargs["total"] == MAX_CONCURRENT_UPLOADS
    assert slots.kwargs["per_account"] == MAX_CONCURRENT_UPLOADS_PER_ACCOUNT
    assert slots.kwargs["wait_seconds"] == UPLOAD_SLOT_WAIT_SECONDS
    # Una cuenta sola no ocupa todos los huecos (S4-13).
    assert 1 <= MAX_CONCURRENT_UPLOADS_PER_ACCOUNT < MAX_CONCURRENT_UPLOADS
    # El primero es el más externo: el 413 por Content-Length va antes de
    # autenticar, y los huecos se toman lo último, ya pasado el CSRF.
    assert stack.index(BodySizeLimitMiddleware) < stack.index(UploadSlotsMiddleware)


class _TrackedSpool(tempfile.SpooledTemporaryFile):  # type: ignore[type-arg]
    """El fichero temporal del parser, contando lo que ocupa en TMPDIR."""

    live: ClassVar[dict[int, int]] = {}
    peak: ClassVar[int] = 0
    rolled: ClassVar[int] = 0

    def write(self, data: Any) -> int:
        written = super().write(data)
        if self._rolled:  # type: ignore[attr-defined]
            cls = type(self)
            cls.live[id(self)] = self.tell()
            cls.peak = max(cls.peak, sum(cls.live.values()))
            cls.rolled = max(cls.rolled, len(cls.live))
        return written

    def close(self) -> None:
        type(self).live.pop(id(self), None)
        super().close()


@pytest.mark.req("RF-IN-01")
@pytest.mark.owasp("LLM10")
def test_la_subida_maxima_se_acepta_y_ocupa_en_tmpdir_su_parte_del_tmpfs(monkeypatch, tmp_path):
    _, size = _api_tmpdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(_TrackedSpool, "live", {})
    monkeypatch.setattr(_TrackedSpool, "peak", 0)
    monkeypatch.setattr(_TrackedSpool, "rolled", 0)
    monkeypatch.setattr(starlette.formparsers, "SpooledTemporaryFile", _TrackedSpool)

    def biggest_pdf(i: int) -> bytes:
        head = pdf_bytes(f"maximo-{i}")
        return head + b"0" * (MAX_PDF_BYTES - len(head))

    files = [(f"maximo-{i}.pdf", biggest_pdf(i)) for i in range(MAX_FILES_PER_UPLOAD)]
    with harness() as h:
        log_in(h, EMAIL)
        response = h.upload(*files)

    assert response.status_code == 200, response.text
    assert [item["outcome"] for item in response.json()["items"]] == ["imported"] * len(files)
    # Todos los ficheros pasaron por el disco temporal, y a la vez.
    assert _TrackedSpool.rolled == MAX_FILES_PER_UPLOAD
    assert MAX_FILES_PER_UPLOAD * MAX_PDF_BYTES <= _TrackedSpool.peak <= MAX_UPLOAD_BODY_BYTES
    assert _TrackedSpool.peak * MAX_CONCURRENT_UPLOADS <= size
