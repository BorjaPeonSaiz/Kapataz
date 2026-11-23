"""PDF de prueba, normales y hostiles, generados en memoria (T-42).

Los normales y los cifrados se generan con ReportLab; la bomba de
descompresión se escribe a mano para controlar el flujo comprimido.
"""

import io
import zlib
from pathlib import Path

from reportlab.lib.pdfencrypt import StandardEncryption
from reportlab.pdfgen.canvas import Canvas

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLES = REPO_ROOT / "samples"
A4 = (595.0, 842.0)


def text_pdf(
    pages: list[list[str]],
    *,
    pagesize: tuple[float, float] = A4,
    encrypt: StandardEncryption | None = None,
) -> bytes:
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=pagesize, encrypt=encrypt, invariant=True)
    for lines in pages:
        y = pagesize[1] - 72
        for line in lines:
            canvas.drawString(72, y, line)
            y -= 16
        canvas.showPage()
    canvas.save()
    return buffer.getvalue()


INVOICE_LINES = [
    "FACTURA F-2026-0007",
    "Fecha: 12 de marzo de 2026",
    "Cliente: Reformas Ejemplo",
    "Sustitución del cuadro eléctrico de la vivienda 1 ud 450,00",
    "Base imponible 450,00  IVA 21 % 94,50  Total 544,50",
]


def password_pdf() -> bytes:
    """Cifrado con contraseña de usuario: no se abre sin ella."""
    return text_pdf(
        [INVOICE_LINES], encrypt=StandardEncryption("usuario", ownerPassword="propietario")
    )


def owner_only_pdf() -> bytes:
    """Cifrado solo con contraseña de propietario: se abre y se lee sin pedir nada."""
    return text_pdf([INVOICE_LINES], encrypt=StandardEncryption("", ownerPassword="propietario"))


def many_pages_pdf(count: int) -> bytes:
    return text_pdf([[f"Página {number} con texto suficiente"] for number in range(count)])


def giant_page_pdf() -> bytes:
    """Una página de 5 × 5 m, el máximo del formato PDF."""
    return text_pdf([INVOICE_LINES], pagesize=(14_400.0, 14_400.0))


def dense_text_pdf(chars: int) -> bytes:
    line = "x" * 100
    return text_pdf([[line] * (chars // 100)], pagesize=(595.0, 842.0 * 4))


def raw_pdf(content_stream: bytes, *, filter_name: str | None = None) -> bytes:
    """PDF de una página escrito a mano con el flujo de contenido dado."""
    stream_dict = f"/Length {len(content_stream)}"
    if filter_name:
        stream_dict += f" /Filter /{filter_name}"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R >>",
        f"<< {stream_dict} >>\nstream\n".encode() + content_stream + b"\nendstream",
    ]
    output = io.BytesIO()
    output.write(b"%PDF-1.7\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(output.tell())
        output.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = output.tell()
    output.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        output.write(f"{offset:010d} 00000 n \n".encode())
    output.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return output.getvalue()


def decompression_bomb_pdf(decompressed_bytes: int) -> bytes:
    """Flujo Flate de ceros que ocupa ``decompressed_bytes`` al descomprimirlo (~1000:1)."""
    compressor = zlib.compressobj(9)
    chunk = b"\x00" * (16 * 1024 * 1024)
    parts = []
    remaining = decompressed_bytes
    while remaining > 0:
        size = min(remaining, len(chunk))
        parts.append(compressor.compress(chunk[:size]))
        remaining -= size
    parts.append(compressor.flush())
    return raw_pdf(b"".join(parts), filter_name="FlateDecode")
