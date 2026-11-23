"""PdfPlumberReader: lectura aislada y con límites de PDF no confiables (ADR-010, T-42).

Cada prueba lanza el proceso aislado real (unas décimas de segundo). La bomba
de descompresión solo se comprueba en Linux, donde el proceso tiene límite de
memoria (en Windows no existe RLIMIT_AS); el CI y la imagen son Linux.
"""

import asyncio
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
