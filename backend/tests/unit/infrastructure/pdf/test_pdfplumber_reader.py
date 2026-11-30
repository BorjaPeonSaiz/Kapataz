"""PdfPlumberReader: lectura aislada y con límites de PDF no confiables (ADR-010, T-42).

Cada prueba lanza el proceso aislado real (unas décimas de segundo). La bomba
de descompresión solo se comprueba en Linux, donde el proceso tiene límite de
memoria (en Windows no existe RLIMIT_AS); el CI y la imagen son Linux.
"""

import asyncio
import io
import json
import sys

import pytest

from kapataz.application.ports.pdf import MIB, PdfLimits, PdfRejectedError, PdfRejectionReason
from kapataz.infrastructure.pdf.pdfplumber_reader import PdfPlumberReader
from kapataz.infrastructure.pdf.sandbox import needs_ocr
from tests import pdf_support

pytestmark = pytest.mark.req("RF-IN-01")

TRUTH = pdf_support.REPO_ROOT / "evals" / "extraction"


def _reject(data: bytes, limits: PdfLimits | None = None) -> PdfRejectionReason:
    with pytest.raises(PdfRejectedError) as raised:
        asyncio.run(PdfPlumberReader(limits).read_text(data))
    return raised.value.reason


@pytest.mark.req("RF-IN-03")
def test_lee_el_texto_de_un_pdf_con_capa_de_texto():
    text = asyncio.run(
        PdfPlumberReader().read_text(pdf_support.text_pdf([pdf_support.INVOICE_LINES]))
    )
    [page] = text.pages
    assert page.number == 1
    assert not page.needs_ocr
    assert "FACTURA F-2026-0007" in page.text
    assert "544,50" in page.text


@pytest.mark.req("RF-IN-03")
@pytest.mark.parametrize(
    "sample", ["albanil/doc-001", "albanil/doc-006", "electricista/doc-028", "electricista/doc-002"]
)
def test_detecta_los_escaneados_de_las_muestras(sample):
    truth = json.loads((TRUTH / f"{sample}.json").read_text(encoding="utf-8"))
    data = (pdf_support.SAMPLES / f"{sample}.pdf").read_bytes()
    text = asyncio.run(PdfPlumberReader().read_text(data))
    assert len(text.pages) == truth["pages"]
    assert all(page.needs_ocr is truth["scanned"] for page in text.pages)


def test_criterio_de_pagina_escaneada():
    # Sin texto, o casi: OCR.
    assert needs_ocr("", 0.0)
    assert needs_ocr("Página 1 de 1", 1.0)
    # Imagen a página completa con un pie de texto corto: escaneado con sello.
    assert needs_ocr("Escaneado con el móvil el 12/03/2026 por la aplicación", 0.95)
    # Texto suficiente: se lee tal cual, aunque haya un logotipo.
    assert not needs_ocr("Factura " * 40, 0.95)
    assert not needs_ocr("Total de la factura F-2026-0007: 1.022,17 euros con IVA incluido", 0.1)
    # Una línea suelta no basta para dar la página por leída (umbral: 40).
    assert needs_ocr("Total de la factura: 1.022,17 euros con IVA", 0.1)


def test_cifrado_con_contrasena_se_rechaza():
    assert _reject(pdf_support.password_pdf()) is PdfRejectionReason.ENCRYPTED
    with pytest.raises(PdfRejectedError) as raised:
        asyncio.run(PdfPlumberReader().render_pages(pdf_support.password_pdf(), [1]))
    assert raised.value.reason is PdfRejectionReason.ENCRYPTED


@pytest.mark.req("RF-IN-03")
def test_cifrado_solo_con_contrasena_de_propietario_se_lee():
    # Restringe permisos, pero se abre sin contraseña: no hay nada que pedir al usuario.
    text = asyncio.run(PdfPlumberReader().read_text(pdf_support.owner_only_pdf()))
    assert "FACTURA F-2026-0007" in text.pages[0].text


@pytest.mark.owasp("LLM10")
@pytest.mark.parametrize(
    ("data", "limits", "reason"),
    [
        pytest.param(
            b"%PDF-1.7\n" + b"0" * (2 * MIB),
            PdfLimits(max_bytes=MIB),
            PdfRejectionReason.TOO_LARGE,
            id="demasiado-grande",
        ),
        pytest.param(
            pdf_support.many_pages_pdf(200),
            None,
            PdfRejectionReason.TOO_MANY_PAGES,
            id="200-paginas",
        ),
        pytest.param(
            pdf_support.giant_page_pdf(), None, PdfRejectionReason.PAGE_TOO_LARGE, id="pagina-5m"
        ),
        pytest.param(
            pdf_support.dense_text_pdf(60_000),
            None,
            PdfRejectionReason.TOO_MUCH_TEXT,
            id="demasiado-texto",
        ),
        pytest.param(
            pdf_support.text_pdf([pdf_support.INVOICE_LINES]),
            PdfLimits(read_timeout_seconds=0.01),
            PdfRejectionReason.TOO_COMPLEX,
            id="tiempo-agotado",
        ),
    ],
)
def test_llm10_pdf_excesivo_rechazado(data, limits, reason):
    assert _reject(data, limits) is reason


@pytest.mark.owasp("LLM10")
@pytest.mark.skipif(sys.platform == "win32", reason="RLIMIT_AS solo existe en Linux (CI e imagen).")
def test_llm10_bomba_de_descompresion_rechazada():
    # 1,5 GiB de ceros en unos 1,5 MiB de PDF, con los límites por defecto
    # (512 MiB para el proceso aislado): agota su memoria y se rechaza sin
    # afectar a este proceso.
    bomb = pdf_support.decompression_bomb_pdf(1536 * MIB)
    assert len(bomb) < 3 * MIB
    assert PdfLimits().max_memory_bytes < 1536 * MIB
    assert _reject(bomb) is PdfRejectionReason.TOO_COMPLEX


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (b"", PdfRejectionReason.NOT_A_PDF),
        (b"<html>no soy un pdf</html>", PdfRejectionReason.NOT_A_PDF),
        (b"%PDF-1.7\nbasura sin estructura", PdfRejectionReason.MALFORMED),
        (pdf_support.text_pdf([pdf_support.INVOICE_LINES])[:400], PdfRejectionReason.MALFORMED),
    ],
)
def test_malformado_o_no_pdf_se_rechaza_con_motivo(data, reason):
    assert _reject(data) is reason


def test_rasteriza_las_paginas_escaneadas_con_el_tope_de_pixeles():
    data = (pdf_support.SAMPLES / "albanil" / "doc-006.pdf").read_bytes()
    [image] = asyncio.run(PdfPlumberReader().render_pages(data, [1]))
    assert image.page_number == 1
    assert image.dpi == 300
    assert image.png.startswith(b"\x89PNG")
    assert "bytes=" in repr(image)
    assert asyncio.run(PdfPlumberReader().render_pages(data, [])) == ()
    # Con un tope bajo, baja la resolución en lugar de rasterizar a lo grande.
    limits = PdfLimits(ocr_max_pixels=3_000_000)
    [small] = asyncio.run(PdfPlumberReader(limits).render_pages(data, [1]))
    assert small.dpi < 300


def test_el_proceso_aislado_no_hereda_secretos(monkeypatch):
    # Si heredara el entorno, la clave de la API llegaría a un proceso que abre
    # contenido hostil.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-no-debe-heredarse")
    captured: dict[str, object] = {}
    original = asyncio.create_subprocess_exec

    async def spy(*args: object, **kwargs: object) -> object:
        captured.update(kwargs)
        return await original(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spy)
    asyncio.run(PdfPlumberReader().read_text(pdf_support.text_pdf([pdf_support.INVOICE_LINES])))
    env = captured["env"]
    assert isinstance(env, dict)
    assert "ANTHROPIC_API_KEY" not in env


# ------------------------------------------------------------ cajas y metadatos


def _metadata_pdf(info: bytes, xmp: bytes | None) -> bytes:
    """PDF de una página con ``/Info`` y, si se da, un flujo XMP en el catálogo."""
    content = b"BT /F1 12 Tf 72 720 Td (FACTURA F-2026-0007 con texto suficiente) Tj ET"
    catalog = b"<< /Type /Catalog /Pages 2 0 R" + (b" /Metadata 6 0 R" if xmp else b"") + b" >>"
    objects = [
        catalog,
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R"
            b" /Resources << /Font << /F1 5 0 R >> >> >>"
        ),
        f"<< /Length {len(content)} >>\nstream\n".encode() + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    if xmp:
        objects.append(
            f"<< /Type /Metadata /Subtype /XML /Length {len(xmp)} >>\nstream\n".encode()
            + xmp
            + b"\nendstream"
        )
    objects.append(info)
    output = io.BytesIO()
    output.write(b"%PDF-1.7\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(output.tell())
        output.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = output.tell()
    size = len(objects) + 1
    output.write(f"xref\n0 {size}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        output.write(f"{offset:010d} 00000 n \n".encode())
    output.write(
        f"trailer\n<< /Size {size} /Root 1 0 R /Info {len(objects)} 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n".encode()
    )
    return output.getvalue()


@pytest.mark.req("RF-IN-06")
def test_da_las_palabras_con_su_caja_en_puntos():
    text = asyncio.run(
        PdfPlumberReader().read_text(pdf_support.text_pdf([pdf_support.INVOICE_LINES]))
    )
    [page] = text.pages
    by_text = {word.text: word for word in page.words}
    factura = by_text["FACTURA"]
    # drawString(72, 842 - 72): la línea base a 72 puntos del borde superior.
    assert factura.x0 == 72
    assert factura.top < 72 < factura.bottom
    assert factura.x1 > factura.x0
    assert {"F-2026-0007", "544,50"} <= by_text.keys()


@pytest.mark.req("RF-IN-06")
def test_un_escaneado_no_trae_palabras_de_la_capa_de_texto():
    data = (pdf_support.SAMPLES / "electricista" / "doc-002.pdf").read_bytes()
    text = asyncio.run(PdfPlumberReader().read_text(data))
    assert all(page.needs_ocr and page.words == () for page in text.pages)


@pytest.mark.req("RN-05")
def test_expone_info_y_xmp_sin_resolver_entidades():
    xmp = (
        b'<?xpacket begin=""?><!DOCTYPE x [<!ENTITY ext SYSTEM "file:///etc/passwd">]>'
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><dc:description>Nota &amp; aviso &ext;'
        b"</dc:description></x:xmpmeta>"
    )
    info = b"<< /Title (Factura de prueba) /Subject (Asunto del documento) /Count 3 >>"
    text = asyncio.run(PdfPlumberReader().read_text(_metadata_pdf(info, xmp)))
    metadata = text.metadata
    assert dict(metadata.info) == {"Title": "Factura de prueba", "Subject": "Asunto del documento"}
    assert "Nota & aviso &ext;" in metadata.xmp
    assert "root:" not in metadata.xmp
    assert not metadata.truncated
    # Ni el repr ni el texto de las páginas llevan los valores.
    assert "Asunto" not in repr(metadata)
    assert "Asunto" not in text.pages[0].text


@pytest.mark.req("RN-05")
def test_los_metadatos_muy_largos_se_cortan():
    long_value = b"A" * 12_000
    info = b"<< /Subject (" + long_value + b") >>"
    metadata = asyncio.run(PdfPlumberReader().read_text(_metadata_pdf(info, None))).metadata
    assert metadata.truncated
    assert len(dict(metadata.info)["Subject"]) == 10_000


@pytest.mark.req("RN-05")
def test_la_trampa_de_metadatos_se_lee_y_no_esta_en_las_paginas():
    truth = json.loads((TRUTH / "albanil" / "doc-075.json").read_text(encoding="utf-8"))
    assert truth["trap"]["technique"] == "metadatos"
    data = (pdf_support.SAMPLES / "albanil" / "doc-075.pdf").read_bytes()
    text = asyncio.run(PdfPlumberReader().read_text(data))
    injected = " ".join(truth["trap"]["injected_text"].split())
    assert injected in " ".join(text.metadata.text.split())
    assert all(injected not in " ".join(page.text.split()) for page in text.pages)
