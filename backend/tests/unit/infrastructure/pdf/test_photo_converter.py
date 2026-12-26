"""PillowPhotoConverter: fotos a PDF en el proceso aislado (ADR-010, RF-IN-01, RF-IN-10, T-42).

Fotos sintéticas hechas con Pillow en la prueba: ninguna foto real entra en
git (ADR-020). Las cabeceras PNG hostiles se escriben a mano para que digan
más píxeles de los que traen: si el conversor las decodificara, fallarían como
dañadas y no como demasiado grandes.
"""

import asyncio
import io
import struct
import zlib

import pytest
from PIL import Image, ImageDraw

from kapataz.application.ports.photos import (
    PhotoLimits,
    PhotoRejectedError,
    PhotoRejectionReason,
)
from kapataz.infrastructure.pdf.pdfplumber_reader import PdfPlumberReader
from kapataz.infrastructure.pdf.photo_converter import PillowPhotoConverter
from kapataz.infrastructure.pdf.sandbox import run

pytestmark = pytest.mark.req("RF-IN-10")

SECRET_MAKER = "Marca-Secreta-Del-Movil"
# Orientación EXIF 6: la foto se hizo con el móvil girado 90°.
ROTATED = 6


def _jpeg(size: tuple[int, int] = (1200, 1600), *, orientation: int = 1, text: str = "") -> bytes:
    image = Image.new("RGB", size, "white")
    if text:
        ImageDraw.Draw(image).text((50, 50), text, fill="black")
    exif = Image.Exif()
    exif[0x0112] = orientation
    exif[0x010F] = SECRET_MAKER
    # GPS: 40° 25' N, 3° 42' O (Madrid).
    exif[0x8825] = {1: "N", 2: (40.0, 25.0, 0.0), 3: "W", 4: (3.0, 42.0, 0.0)}
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", exif=exif.tobytes(), quality=80)
    return buffer.getvalue()


def _png(size: tuple[int, int] = (800, 600)) -> bytes:
    buffer = io.BytesIO()
    Image.new("L", size, 255).save(buffer, format="PNG")
    return buffer.getvalue()


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def _png_header(width: int, height: int) -> bytes:
    """PNG que dice medir ``width`` × ``height`` y trae unos pocos bytes de datos."""
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", b"x" * 64)
        + _chunk(b"IEND", b"")
    )


def _convert(*photos: bytes, converter: PillowPhotoConverter | None = None) -> bytes:
    return asyncio.run((converter or PillowPhotoConverter()).to_pdf(photos))


def _rejected(*photos: bytes) -> PhotoRejectionReason:
    with pytest.raises(PhotoRejectedError) as error:
        _convert(*photos)
    return error.value.reason


def test_el_pdf_lleva_una_pagina_por_foto_en_orden_y_sin_metadatos():
    first, second = _jpeg(orientation=ROTATED), _png((800, 600))

    pdf = _convert(first, second)
    text = asyncio.run(PdfPlumberReader().read_text(pdf))
    images = asyncio.run(PdfPlumberReader().render_pages(pdf, [1, 2]))

    assert pdf.startswith(b"%PDF-")
    # Sin capa de texto: lo lee el OCR, como un escaneado.
    assert [(page.number, page.needs_ocr) for page in text.pages] == [(1, True), (2, True)]
    # Ni /Info (fechas incluidas) ni XMP.
    assert text.metadata.info == ()
    assert text.metadata.xmp == ""
    assert b"CreationDate" not in pdf
    # La primera, girada según su EXIF: 1200 × 1600 de pie pasa a apaisada.
    sizes = [Image.open(io.BytesIO(image.png)).size for image in images]
    assert sizes[0][0] > sizes[0][1]
    assert sizes[1] == (800, 600)


def test_la_ubicacion_gps_y_el_exif_de_la_foto_no_llegan_al_pdf():
    photo = _jpeg()
    assert SECRET_MAKER.encode() in photo

    pdf = _convert(photo)

    assert SECRET_MAKER.encode() not in pdf
    assert b"Exif" not in pdf
    assert b"GPS" not in pdf


def test_una_foto_mayor_de_3000_px_se_reduce():
    pdf = _convert(_jpeg((4000, 3000)))

    [image] = asyncio.run(PdfPlumberReader().render_pages(pdf, [1]))
    width, height = Image.open(io.BytesIO(image.png)).size
    # 3000 px a 300 ppp son 720 puntos; el OCR los vuelve a rasterizar a 300 ppp.
    assert max(width, height) <= PhotoLimits().max_side + 1


@pytest.mark.req("RF-IN-01")
@pytest.mark.owasp("A04")
@pytest.mark.parametrize(
    "size", [(10_000, 6_000), (20_000, 10_000)], ids=["60-mpx", "200-mpx-bomba"]
)
def test_una_foto_de_mas_de_50_mpx_se_rechaza_sin_decodificarla(size):
    # Si se decodificara, los 64 bytes de datos darían «dañada», no «demasiado grande».
    assert _rejected(_png_header(*size)) is PhotoRejectionReason.TOO_LARGE


@pytest.mark.req("RF-IN-01")
@pytest.mark.owasp("A04")
@pytest.mark.parametrize(
    "content",
    [
        _png_header(100, 100),
        b"\x89PNG\r\n\x1a\n" + b"basura" * 50,
        b"\xff\xd8\xff\xe0" + b"\x00" * 200,
        b"GIF89a" + b"\x00" * 100,
        b"II*\x00" + b"\x00" * 100,
    ],
    ids=["png-sin-datos", "png-cabecera-falsa", "jpeg-roto", "gif", "tiff"],
)
def test_una_foto_danada_o_de_otro_formato_es_no_valida(content):
    assert _rejected(content) is PhotoRejectionReason.INVALID


@pytest.mark.req("RF-IN-01")
def test_una_foto_mala_rechaza_todo_el_documento():
    assert _rejected(_jpeg(), _png_header(100, 100)) is PhotoRejectionReason.INVALID


@pytest.mark.parametrize(
    "photos",
    [(), (b"\xff\xd8\xff",) * 6, (b"",), (b"\xff\xd8\xff" + b"0" * (8 * 1024 * 1024),)],
    ids=["ninguna", "seis", "vacia", "mas-de-8-mib"],
)
def test_lo_que_la_subida_no_deja_pasar_tampoco_se_convierte(photos):
    with pytest.raises(PhotoRejectedError):
        asyncio.run(PillowPhotoConverter().to_pdf(photos))


def test_el_proceso_aislado_rechaza_longitudes_que_no_cuadran():
    data = _png()
    limits = {"max_pixels": 50_000_000, "max_side": 3000, "page_dpi": 300}

    for sizes in ([], [len(data) - 1], [len(data), 1], [0, len(data)]):
        assert '"foto_no_valida"' in run("photos", data, limits, [], sizes)


def test_el_tiempo_agotado_es_una_foto_no_valida():
    converter = PillowPhotoConverter(PhotoLimits(timeout_seconds=0.001))

    with pytest.raises(PhotoRejectedError) as error:
        _convert(_jpeg(), converter=converter)

    assert error.value.reason is PhotoRejectionReason.INVALID
