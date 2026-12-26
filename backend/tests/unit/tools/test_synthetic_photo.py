"""Fotos simuladas de ``synthetic.photo`` (Bloque 9b, fase 3b; ADR-020).

Lo que necesita la medida de docs/04 §4.8: una foto por página, deterministas
por semilla, que la subida y el conversor aceptan, y distintas por perfil.
"""

import asyncio
import io
import json

import pytest
from PIL import Image

from kapataz.application.ports.photos import PhotoLimits
from kapataz.infrastructure.pdf.photo_converter import PillowPhotoConverter
from synthetic.photo import PHOTO_SIZE, PhotoProfile, Severity, photo_seed, photograph_pdf
from tests.unit.tools.synthetic_support import EVALS, REPO_ROOT, SAMPLES

pytestmark = [pytest.mark.req("RF-IN-01"), pytest.mark.req("RF-IN-10")]

ONE_PAGE = SAMPLES / "electricista" / "doc-003.pdf"


@pytest.fixture(scope="module")
def one_page() -> bytes:
    return ONE_PAGE.read_bytes()


def test_una_foto_jpeg_por_pagina_dentro_de_los_limites_de_la_subida(one_page):
    limits = PhotoLimits()

    photos = photograph_pdf(one_page, seed=1, profile=PhotoProfile.BUENA)

    assert len(photos) == 1
    image = Image.open(io.BytesIO(photos[0]))
    assert image.format == "JPEG"
    assert image.size == PHOTO_SIZE
    assert image.size[0] * image.size[1] <= limits.max_pixels
    assert len(photos[0]) <= limits.max_photo_bytes


def test_misma_semilla_misma_foto_y_otra_semilla_otra(one_page):
    first = photograph_pdf(one_page, seed=7, profile=PhotoProfile.SOMBRA)
    again = photograph_pdf(one_page, seed=7, profile=PhotoProfile.SOMBRA)
    other = photograph_pdf(one_page, seed=8, profile=PhotoProfile.SOMBRA)

    assert first == again
    assert first != other


def test_la_semilla_depende_del_documento_el_perfil_y_el_grado():
    seeds = {
        photo_seed(1, document, profile, severity)
        for document in ("albanil/doc-001", "albanil/doc-002")
        for profile in PhotoProfile
        for severity in Severity
    }

    assert len(seeds) == 2 * len(PhotoProfile) * len(Severity)
    assert photo_seed(1, "albanil/doc-001", PhotoProfile.GIRO, Severity.LEVE) == photo_seed(
        1, "albanil/doc-001", PhotoProfile.GIRO, Severity.LEVE
    )


def test_poca_luz_oscurece_la_foto(one_page):
    def brightness(photo: bytes) -> float:
        histogram = Image.open(io.BytesIO(photo)).convert("L").histogram()
        return sum(value * count for value, count in enumerate(histogram)) / sum(histogram)

    normal = photograph_pdf(one_page, seed=3, profile=PhotoProfile.BUENA)[0]
    dark = photograph_pdf(one_page, seed=3, profile=PhotoProfile.POCA_LUZ, severity=Severity.FUERTE)

    assert brightness(dark[0]) < 0.6 * brightness(normal)


@pytest.mark.slow
def test_el_conversor_de_la_ingesta_acepta_las_fotos_de_un_documento_de_dos_paginas():
    truth = next(
        data
        for path in sorted(EVALS.glob("*/doc-*.json"))
        if (data := json.loads(path.read_text(encoding="utf-8")))["pages"] == 2
    )
    two_pages = (REPO_ROOT / truth["pdf"]).read_bytes()
    photos = photograph_pdf(two_pages, seed=5, profile=PhotoProfile.GIRO, severity=Severity.FUERTE)

    pdf = asyncio.run(PillowPhotoConverter().to_pdf(photos))

    assert len(photos) == 2
    assert pdf.startswith(b"%PDF-")
