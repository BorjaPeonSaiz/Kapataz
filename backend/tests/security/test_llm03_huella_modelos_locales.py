"""Los modelos locales son los fijados, con su huella (LLM03, S-09, ADR-022).

- spaCy ``es_core_news_md`` (seudonimización, ADR-030): la versión instalada
  es la de ``uv.lock``, el lockfile la fija con su SHA-256 y los ficheros
  instalados coinciden con las huellas del ``RECORD`` del wheel, que uv ya
  comprobó contra el lockfile al instalarlo.
- Tesseract ``spa.traineddata`` (OCR, ADR-010): la huella coincide con la que
  fija el ``Dockerfile``, la misma que comprueba el build de la imagen. Sin
  Tesseract se omite, salvo que ``KAPATAZ_REQUIRE_TESSERACT=1`` lo exija (CI).
"""

import base64
import hashlib
import importlib.metadata
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import pytest

from tests.pdf_support import REPO_ROOT

pytestmark = [pytest.mark.owasp("LLM03")]

SPACY_MODEL = "es_core_news_md"
TESSERACT_REQUIRED = os.environ.get("KAPATAZ_REQUIRE_TESSERACT") == "1"
TESSERACT = shutil.which("tesseract")
SKIP_REASON = "Tesseract no está instalado (KAPATAZ_REQUIRE_TESSERACT=1 lo exige en CI)."


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _dockerfile_args() -> dict[str, str]:
    text = (REPO_ROOT / "Dockerfile").read_text("utf-8")
    return dict(re.findall(r"^ARG\s+(\w+)=(\S+)\s*$", text, flags=re.MULTILINE))


def _locked_spacy_model() -> dict[str, Any]:
    lock = tomllib.loads((REPO_ROOT / "backend" / "uv.lock").read_text("utf-8"))
    name = SPACY_MODEL.replace("_", "-")
    matches = [package for package in lock["package"] if package["name"] == name]
    assert len(matches) == 1, f"{name} no está fijado en uv.lock."
    return matches[0]


def _check_spacy_model() -> None:
    locked = _locked_spacy_model()
    version = locked["version"]
    wheels = locked["wheels"]
    assert len(wheels) == 1
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", wheels[0]["hash"]), "Wheel sin huella en uv.lock."
    assert f"/{SPACY_MODEL}-{version}/" in wheels[0]["url"]

    distribution = importlib.metadata.distribution(SPACY_MODEL)
    assert distribution.version == version

    files = [file for file in distribution.files or [] if file.hash is not None]
    weights = [file for file in files if file.name in {"model", "vectors", "strings.json"}]
    assert weights, "El RECORD del modelo no lista sus pesos."
    for file in files:
        assert file.hash is not None
        assert file.hash.mode == "sha256"
        digest = hashlib.sha256(Path(str(file.locate())).read_bytes()).digest()
        expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        assert expected == file.hash.value, f"{file} no coincide con el RECORD del wheel."


def _check_tesseract_spa() -> None:
    pinned = _dockerfile_args().get("TESSERACT_SPA_SHA256")
    assert pinned is not None, "El Dockerfile no fija la huella de spa.traineddata."
    assert re.fullmatch(r"[0-9a-f]{64}", pinned)

    assert TESSERACT is not None, "Falta el binario de Tesseract."
    listed = subprocess.run(  # noqa: S603 - binario del sistema, sin entrada externa
        [TESSERACT, "--list-langs"], capture_output=True, text=True, check=True, timeout=30
    )
    header = re.search(r'"(?P<dir>[^"]+)"', listed.stdout + listed.stderr)
    assert header is not None, "Tesseract no indica su directorio de modelos."
    model = Path(header["dir"]) / "spa.traineddata"
    assert model.is_file(), "Falta spa.traineddata."
    assert _sha256(model) == pinned, "spa.traineddata no es el modelo fijado en el Dockerfile."


@pytest.mark.parametrize(
    "check",
    [
        pytest.param(_check_spacy_model, id="spacy", marks=pytest.mark.req("RNF-17")),
        pytest.param(
            _check_tesseract_spa,
            id="tesseract",
            marks=[
                pytest.mark.req("RF-IN-03"),
                pytest.mark.skipif(
                    TESSERACT is None and not TESSERACT_REQUIRED,
                    reason=SKIP_REASON,
                ),
            ],
        ),
    ],
)
def test_llm03_huella_modelos_locales(check):
    check()
