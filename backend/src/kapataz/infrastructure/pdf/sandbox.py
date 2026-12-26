"""Proceso aislado que abre un PDF o unas fotos no confiables (T-42, LC-D).

``PdfPlumberReader`` lo lanza con ``python -m kapataz.infrastructure.pdf.sandbox``
para cada documento: el PDF entra por la entrada estándar y el resultado sale en
JSON por la salida estándar. Así un PDF bomba o diseñado para agotar la CPU
solo tumba este proceso, que el padre mata al agotar el tiempo, y nunca el
worker ni los demás documentos de la cola.

En Linux (producción y CI) el proceso fija antes de leer nada un límite de
memoria virtual (``RLIMIT_AS``), de tiempo de CPU (``RLIMIT_CPU``) y de
procesos (``RLIMIT_NPROC`` a 0: no puede crear procesos ni hilos), y el padre
lo lanza en un grupo propio que mata entero al agotar el tiempo
(``untrusted_process.py``). Así, si un PDF explota PDFium o pdfminer, el
código del atacante no deja ningún proceso vivo detrás. En Windows no existen
esos límites; queda el tiempo de reloj que aplica el padre.

Nunca escribe en la salida nada del contenido salvo el texto extraído, las
cajas de sus palabras y los metadatos (``/Info`` y XMP, acotados), y los
errores solo llevan el motivo tipado y el nombre de la excepción.

Fotos (operación ``photos``, ADR-010, RF-IN-10)
    Las fotos de un documento entran seguidas por la entrada estándar, con sus
    longitudes en la petición, y sale el PDF que las sustituye: una página por
    foto, en escala de grises, con el contraste ajustado, girada según su EXIF,
    reducida a ``max_side`` píxeles de lado mayor, enderezada (``_skew_angle``)
    y sin metadatos (ni el EXIF de la foto ni las fechas del PDF). Solo se abren JPEG y PNG, y antes
    de decodificar se miran los píxeles que dice la cabecera. Una foto que queda
    con menos de ``_MIN_PHOTO_SIDE`` píxeles de lado menor se rechaza.

Criterio de página escaneada
    Una página necesita OCR si su capa de texto tiene menos de
    ``MIN_TEXT_CHARS`` caracteres alfanuméricos, o si las imágenes cubren al
    menos ``SCANNED_IMAGE_COVERAGE`` de la página y el texto tiene menos de
    ``MIN_TEXT_CHARS_OVER_IMAGE``. El segundo caso es el escaneado al que el
    programa de escaneo le añade un encabezado o un pie de texto («Escaneado con
    ...», «Página 1»). Un escaneado con capa de texto invisible (PDF «buscable»)
    tiene texto suficiente y se lee sin OCR, como el resto.
"""

import base64
import html
import io
import json
import re
import sys
from collections.abc import Sequence
from typing import Any

MIN_TEXT_CHARS = 40
MIN_TEXT_CHARS_OVER_IMAGE = 200
SCANNED_IMAGE_COVERAGE = 0.5

# Motivos que entiende el padre. Son los valores de PdfRejectionReason; no se
# importa para que este proceso cargue lo mínimo antes de fijar los límites.
_ENCRYPTED = "cifrado"
_MALFORMED = "malformado"
_NO_PAGES = "sin_paginas"
_TOO_MANY_PAGES = "demasiadas_paginas"
_PAGE_TOO_LARGE = "pagina_demasiado_grande"
_TOO_MUCH_TEXT = "demasiado_texto"
_TOO_COMPLEX = "demasiado_complejo"
# Los de PhotoRejectionReason.
_PHOTO_TOO_LARGE = "foto_demasiado_grande"
_PHOTO_INVALID = "foto_no_valida"
_PHOTO_FORMATS = ("JPEG", "PNG")
# Lado menor de una foto ya reducida: menos de 1 cm a 300 ppp no es una hoja, y
# Tesseract falla con las de uno a tres píxeles.
_MIN_PHOTO_SIDE = 100

# Enderezado de las fotos (docs/04 §7.10). El ángulo se busca de -15° a 15°, de
# medio en medio grado, en la foto reducida a un cuarto.
_SKEW_REDUCTION = 4
_SKEW_STEP_DEGREES = 0.5
_SKEW_MAX_STEPS = 30
# Tinta: al menos 20 niveles de gris más oscura que la media de su entorno. Con
# un gris fijo, una mesa oscura o una sombra pasan por tinta.
_INK_NEIGHBORHOOD = 12
_INK_CONTRAST = 20
# Gris de las esquinas que quedan vacías al girar.
_SKEW_FILL = 128


class _RejectedError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def apply_resource_limits(max_memory_bytes: int, cpu_seconds: int) -> None:
    """Memoria, CPU y ningún proceso ni hilo nuevo. Antes de importar los lectores."""
    if sys.platform != "win32":
        import resource  # noqa: PLC0415 - solo existe en Unix

        resource.setrlimit(resource.RLIMIT_AS, (max_memory_bytes, max_memory_bytes))
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
        # En Linux cuenta también los hilos. Root no está sujeto a este límite
        # (el contenedor corre con el uid 10001).
        resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))


def _meaningful_chars(text: str) -> int:
    return sum(char.isalnum() for char in text)


def _image_coverage(page: Any) -> float:  # noqa: ANN401 - pdfplumber no publica tipos
    page_area = float(page.width) * float(page.height)
    if page_area <= 0:
        return 0.0
    covered = 0.0
    for image in page.images:
        width = max(0.0, float(image["x1"]) - float(image["x0"]))
        height = max(0.0, float(image["bottom"]) - float(image["top"]))
        covered += width * height
    return min(1.0, covered / page_area)


def needs_ocr(text: str, image_coverage: float) -> bool:
    """Criterio de página escaneada (ver el docstring del módulo)."""
    chars = _meaningful_chars(text)
    if chars < MIN_TEXT_CHARS:
        return True
    return image_coverage >= SCANNED_IMAGE_COVERAGE and chars < MIN_TEXT_CHARS_OVER_IMAGE


def _check_page_size(width: float, height: float, max_side: float) -> None:
    if width <= 0 or height <= 0:
        raise _RejectedError(_MALFORMED)
    if max(width, height) > max_side:
        raise _RejectedError(_PAGE_TOO_LARGE)


def _read_text(data: bytes, limits: dict[str, Any]) -> dict[str, Any]:
    import pdfplumber  # noqa: PLC0415 - después de fijar los límites
    from pdfminer.pdfdocument import PDFEncryptionError  # noqa: PLC0415
    from pdfplumber.utils.exceptions import PdfminerException  # noqa: PLC0415

    try:
        pdf = pdfplumber.open(io.BytesIO(data))
    except PdfminerException as error:
        cause = error.args[0] if error.args else None
        if isinstance(cause, PDFEncryptionError):
            raise _RejectedError(_ENCRYPTED) from None
        raise _RejectedError(_MALFORMED) from None
    with pdf:
        pages = pdf.pages
        if not pages:
            raise _RejectedError(_NO_PAGES)
        if len(pages) > limits["max_pages"]:
            raise _RejectedError(_TOO_MANY_PAGES)
        result = []
        for number, page in enumerate(pages, start=1):
            _check_page_size(float(page.width), float(page.height), limits["max_page_side_points"])
            text = page.extract_text() or ""
            if len(text) > limits["max_chars_per_page"]:
                raise _RejectedError(_TOO_MUCH_TEXT)
            scanned = needs_ocr(text, _image_coverage(page))
            result.append(
                {
                    "number": number,
                    "text": text,
                    "needs_ocr": scanned,
                    # Las de un escaneado las da el OCR, con el texto que se usa.
                    "words": [] if scanned else _words(page),
                }
            )
            # Libera los objetos de la página: un documento de 50 páginas no
            # tiene por qué tenerlas todas en memoria.
            page.close()
        metadata = _metadata(pdf)
    return {"pages": result, "metadata": metadata}


def _words(page: Any) -> list[list[object]]:  # noqa: ANN401 - pdfplumber no publica tipos
    """Palabras de la capa de texto: ``[texto, x0, top, x1, bottom]`` en puntos, sin redondear.

    El número de palabras está acotado por ``max_chars_per_page``, que ya se
    ha comprobado con el texto de la página.
    """
    return [
        [
            str(word["text"]),
            float(word["x0"]),
            float(word["top"]),
            float(word["x1"]),
            float(word["bottom"]),
        ]
        for word in page.extract_words()
    ]


# Metadatos (ADR-010): solo para las reglas locales, nunca para Claude. Topes
# para que un PDF no cuele un texto enorme por aquí.
MAX_METADATA_KEYS = 100
MAX_METADATA_VALUE_CHARS = 10_000
MAX_METADATA_CHARS = 50_000
_XML_TAG = re.compile(r"<[^>]*>")


def _metadata_text(value: object) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, (int, float)):
        return None
    if isinstance(value, (list, tuple)):
        parts = [part for part in (_metadata_text(item) for item in value) if part]
        return " ".join(parts) or None
    return None


def _xmp_text(pdf: Any) -> str:  # noqa: ANN401 - pdfplumber no publica tipos
    """Texto del flujo XMP sin las etiquetas. No se usa un analizador XML.

    Un XMP hostil puede declarar entidades externas o anidadas (XXE, «billion
    laughs»): aquí no se resuelve ninguna, solo se quitan las etiquetas y se
    traducen las entidades predefinidas de XML.
    """
    from pdfminer.pdftypes import PDFStream, resolve1  # noqa: PLC0415 - después de los límites

    reference = pdf.doc.catalog.get("Metadata")
    if reference is None:
        return ""
    stream = resolve1(reference)
    if not isinstance(stream, PDFStream):
        return ""
    raw = stream.get_data()[: MAX_METADATA_CHARS * 4]
    without_tags = _XML_TAG.sub(" ", raw.decode("utf-8", errors="replace"))
    return " ".join(html.unescape(without_tags).split())


def _metadata(pdf: Any) -> dict[str, Any]:  # noqa: ANN401 - pdfplumber no publica tipos
    info: list[list[str]] = []
    truncated = False
    for key, value in list(pdf.metadata.items()):
        text = _metadata_text(value)
        if not text or not text.strip():
            continue
        if len(info) == MAX_METADATA_KEYS:
            truncated = True
            break
        if len(text) > MAX_METADATA_VALUE_CHARS:
            text, truncated = text[:MAX_METADATA_VALUE_CHARS], True
        info.append([str(key)[:100], text])
    try:
        xmp = _xmp_text(pdf)
    except Exception:  # noqa: BLE001 - un XMP ilegible no impide leer el documento
        xmp = ""
    used = sum(len(value) for _, value in info)
    if used + len(xmp) > MAX_METADATA_CHARS:
        xmp, truncated = xmp[: max(0, MAX_METADATA_CHARS - used)], True
    return {"info": info, "xmp": xmp, "truncated": truncated}


def _render_scale(width: float, height: float, limits: dict[str, Any]) -> float:
    """Escala de rasterización: ``ocr_dpi`` salvo que supere los píxeles permitidos."""
    max_pixels = limits["ocr_max_pixels"]
    for dpi in range(limits["ocr_dpi"], limits["ocr_min_dpi"] - 1, -25):
        scale = dpi / 72
        if width * scale * height * scale <= max_pixels:
            return scale
    raise _RejectedError(_PAGE_TOO_LARGE)


def _render(data: bytes, page_numbers: Sequence[int], limits: dict[str, Any]) -> dict[str, Any]:
    import pypdfium2  # noqa: PLC0415 - después de fijar los límites

    try:
        document = pypdfium2.PdfDocument(data)
    except pypdfium2.PdfiumError as error:
        if "password" in str(error).lower():
            raise _RejectedError(_ENCRYPTED) from None
        raise _RejectedError(_MALFORMED) from None
    images = []
    try:
        if len(document) > limits["max_pages"]:
            raise _RejectedError(_TOO_MANY_PAGES)
        for number in page_numbers:
            if not 1 <= number <= len(document):
                raise _RejectedError(_MALFORMED)
            page = document[number - 1]
            try:
                width, height = page.get_size()
                _check_page_size(width, height, limits["max_page_side_points"])
                scale = _render_scale(width, height, limits)
                bitmap = page.render(scale=scale, grayscale=True)
                image = bitmap.to_pil()
                buffer = io.BytesIO()
                image.save(buffer, format="PNG")
            finally:
                page.close()
            images.append(
                {
                    "page_number": number,
                    "dpi": round(scale * 72),
                    "png": base64.b64encode(buffer.getvalue()).decode("ascii"),
                }
            )
    finally:
        document.close()
    return {"images": images}


def _split_photos(data: bytes, sizes: Sequence[int]) -> list[bytes]:
    if not sizes or any(size <= 0 for size in sizes) or sum(sizes) != len(data):
        raise _RejectedError(_PHOTO_INVALID)
    photos, position = [], 0
    for size in sizes:
        photos.append(data[position : position + size])
        position += size
    return photos


def _skew_angle(gray: Any) -> float:  # noqa: ANN401 - Image de Pillow
    """Grados que hay que girar la foto para que sus renglones queden horizontales.

    Es el ángulo que más separa los renglones de los huecos: el que da la mayor
    varianza a la cantidad de tinta de cada fila. 0 si no hay tinta.
    """
    from PIL import Image, ImageChops, ImageFilter  # noqa: PLC0415 - después de los límites

    small = gray.reduce(_SKEW_REDUCTION)
    around = small.filter(ImageFilter.BoxBlur(_INK_NEIGHBORHOOD))
    ink = ImageChops.subtract(around, small).point(
        lambda value: 255 if value >= _INK_CONTRAST else 0
    )

    def separation(angle: float) -> float:
        rotated = ink.rotate(angle, resample=Image.Resampling.BILINEAR)
        rows = rotated.resize((1, ink.height), Image.Resampling.BOX).tobytes()
        mean = sum(rows) / len(rows)
        return sum((row - mean) ** 2 for row in rows)

    # Del más pequeño al más grande: con empate, gana girar menos.
    steps = sorted(range(-_SKEW_MAX_STEPS, _SKEW_MAX_STEPS + 1), key=abs)
    return max((step * _SKEW_STEP_DEGREES for step in steps), key=separation)


def _photo_page(data: bytes, limits: dict[str, Any]) -> Any:  # noqa: ANN401 - Image de Pillow
    """Una foto como página: abierta solo si es JPEG o PNG y no pasa de ``max_pixels``."""
    from PIL import Image, ImageOps  # noqa: PLC0415 - después de fijar los límites

    # Si algo decodificara más de la cuenta, Pillow corta con
    # DecompressionBombError al doble de esto.
    Image.MAX_IMAGE_PIXELS = limits["max_pixels"]
    try:
        image = Image.open(io.BytesIO(data), formats=_PHOTO_FORMATS)
    except Image.DecompressionBombError:
        # Más del doble de ``max_pixels`` en la cabecera: tampoco se decodifica.
        raise _RejectedError(_PHOTO_TOO_LARGE) from None
    width, height = image.size
    if width <= 0 or height <= 0:
        raise _RejectedError(_PHOTO_INVALID)
    if width * height > limits["max_pixels"]:
        # Visto en la cabecera: la foto no se decodifica.
        raise _RejectedError(_PHOTO_TOO_LARGE)
    side = limits["max_side"]
    # En un JPEG, decodifica ya reducida (1/2, 1/4 o 1/8) y en grises: menos
    # memoria y menos CPU. En un PNG no hace nada.
    image.draft("L", (side, side))
    gray = ImageOps.exif_transpose(image.convert("L"))
    gray.thumbnail((side, side))
    if min(gray.size) < _MIN_PHOTO_SIDE:
        raise _RejectedError(_PHOTO_INVALID)
    angle = _skew_angle(gray)
    if angle:
        # ``expand``: si la hoja llena la foto, no se pierde lo de las esquinas.
        gray = gray.rotate(
            angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=_SKEW_FILL
        )
    gray = ImageOps.autocontrast(gray, cutoff=1)
    # Una imagen nueva con solo los píxeles: nada del EXIF ni de los
    # fragmentos de texto de la foto llega al PDF.
    return Image.frombytes("L", gray.size, gray.tobytes())


def _photos_to_pdf(data: bytes, sizes: Sequence[int], limits: dict[str, Any]) -> dict[str, Any]:
    # Un fallo del decodificador lo convierte ``run`` en foto no válida, o
    # demasiado grande si agota la memoria.
    pages = [_photo_page(photo, limits) for photo in _split_photos(data, sizes)]
    buffer = io.BytesIO()
    pages[0].save(
        buffer,
        format="PDF",
        save_all=True,
        append_images=pages[1:],
        resolution=float(limits["page_dpi"]),
        # Sin fechas ni ningún otro dato en el diccionario /Info.
        creationDate=None,
        modDate=None,
    )
    return {"pdf": base64.b64encode(buffer.getvalue()).decode("ascii")}


def run(
    operation: str,
    data: bytes,
    limits: dict[str, Any],
    page_numbers: Sequence[int],
    sizes: Sequence[int] = (),
) -> str:
    """Ejecuta la operación y devuelve el JSON de respuesta. Nunca lanza."""
    photos = operation == "photos"
    try:
        if operation == "text":
            result = _read_text(data, limits)
        elif operation == "render":
            result = _render(data, page_numbers, limits)
        elif photos:
            result = _photos_to_pdf(data, sizes, limits)
        else:
            return json.dumps({"rejected": _MALFORMED, "detail": "operacion"})
    except _RejectedError as rejected:
        return json.dumps({"rejected": rejected.reason})
    except (MemoryError, RecursionError) as error:
        reason = _PHOTO_TOO_LARGE if photos else _TOO_COMPLEX
        return json.dumps({"rejected": reason, "detail": type(error).__name__})
    except Exception as error:  # noqa: BLE001 - cualquier fallo del lector es un PDF ilegible
        exhausted = _resource_exhaustion(error)
        if exhausted is not None:
            reason = _PHOTO_TOO_LARGE if photos else _TOO_COMPLEX
            return json.dumps({"rejected": reason, "detail": exhausted})
        reason = _PHOTO_INVALID if photos else _MALFORMED
        return json.dumps({"rejected": reason, "detail": type(error).__name__})
    return json.dumps(result, ensure_ascii=False)


def _resource_exhaustion(error: BaseException) -> str | None:
    """Memoria o recursión agotadas dentro de otra excepción.

    pdfplumber envuelve en ``PdfminerException`` cualquier error de pdfminer,
    también el ``MemoryError`` de una bomba de descompresión.
    """
    seen: list[BaseException] = []
    pending: list[BaseException] = [error]
    while pending and len(seen) < 10:  # noqa: PLR2004 - cadena de excepciones acotada
        current = pending.pop()
        if any(current is item for item in seen):
            continue
        seen.append(current)
        if isinstance(current, (MemoryError, RecursionError)):
            return type(current).__name__
        pending.extend(arg for arg in current.args if isinstance(arg, BaseException))
        pending.extend(item for item in (current.__cause__, current.__context__) if item)
    return None


def main() -> None:
    operation = sys.argv[1]
    request = json.loads(sys.argv[2])
    limits: dict[str, Any] = request["limits"]
    apply_resource_limits(limits["max_memory_bytes"], limits["cpu_seconds"])
    data = sys.stdin.buffer.read()
    output = run(operation, data, limits, request.get("pages", []), request.get("sizes", []))
    sys.stdout.buffer.write(output.encode("utf-8"))
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
