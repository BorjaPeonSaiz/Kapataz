"""TesseractOcr: OCR en español con el binario de Tesseract de la imagen (ADR-010).

Se llama al binario directamente, sin envoltorio de Python: la imagen entra por
la entrada estándar y el texto sale por la salida estándar, sin ficheros
temporales (el contenedor es de solo lectura y /tmp es pequeño). Cada página
tiene un tiempo máximo y al agotarlo se mata el grupo del proceso.

La imagen viene de un documento no confiable. Tesseract recibe un entorno
mínimo (sin los secretos de la app), corre en un grupo propio y, en Unix, con
la memoria limitada y sin poder crear procesos ni hilos
(``untrusted_process.py``); con
``OMP_THREAD_LIMIT=1``, OpenMP trabaja en el hilo principal.

Una sola pasada da el texto y las cajas de las palabras (para resaltar los
campos en la revisión, RF-IN-06): con las salidas ``tsv`` y ``txt`` a la vez,
Tesseract escribe primero la tabla TSV, con su cabecera fija y doce columnas
separadas por tabuladores, y después el texto, que nunca lleva tabuladores. El
texto es el mismo que con ``txt`` solo (comprobado con Tesseract 5.5.0, el de
la imagen). Si la salida no tiene esa forma, el OCR falla.

El tope de píxeles de ``PdfPlumberReader`` no basta para acotar la memoria: con
una página de 40 megapíxeles llena de texto diminuto, Tesseract pasa de 1 GiB
(docs/operacion/despliegue.md §12.5).
"""

import asyncio
import os
import shutil
from typing import Final

import structlog

from kapataz.application.ports.pdf import (
    MIB,
    OcrError,
    OcrTimeoutError,
    PageImage,
    RecognizedText,
    TextWord,
)
from kapataz.infrastructure.pdf.untrusted_process import (
    NEW_SESSION,
    confined,
    kill_process_group,
)
from kapataz.infrastructure.pdf.words import word_box

_log = structlog.get_logger(__name__)

LANGUAGE = "spa"
# Segmentación automática de la página sin detección de orientación: el modo
# por defecto de Tesseract, explícito para que no cambie entre versiones.
PAGE_SEGMENTATION_MODE = "3"
# Binarización de Sauvola, con un umbral por zona: lee las fotos con sombras.
# Solo para las fotos: en un escaneado, la de siempre (docs/04 §7.10).
PHOTO_OPTIONS: Final = ("-c", "thresholding_method=2")
# Lo único que necesita Tesseract del entorno (SYSTEMROOT, solo en Windows).
_INHERITED_ENV = ("PATH", "TESSDATA_PREFIX", "SYSTEMROOT", "LANG", "LC_ALL")
# Cabecera de la salida TSV de Tesseract 4 y 5.
TSV_HEADER: Final = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"
)
_TSV_COLUMNS: Final = 12
_WORD_LEVEL: Final = "5"
_POINTS_PER_INCH: Final = 72


class TesseractOcr:
    def __init__(
        self,
        *,
        timeout_seconds: float = 60.0,
        max_memory_bytes: int = 512 * MIB,
        binary: str | None = None,
    ) -> None:
        self._timeout = timeout_seconds
        self._max_memory_bytes = max_memory_bytes
        self._binary = binary or shutil.which("tesseract")

    @property
    def available(self) -> bool:
        return self._binary is not None

    async def recognize(self, image: PageImage, *, photo: bool = False) -> RecognizedText:
        if self._binary is None:
            raise OcrError("Tesseract no está instalado.")
        # Un hilo por proceso: el worker tiene una CPU (docker-compose.yml) y
        # varios hilos de OpenMP solo compiten entre sí. Además, con
        # ``confined`` OpenMP no puede crear hilos.
        # Entorno mínimo: el proceso hijo no hereda los secretos de la app.
        env = {name: os.environ[name] for name in _INHERITED_ENV if name in os.environ}
        env["OMP_THREAD_LIMIT"] = "1"
        command = [
            self._binary,
            "stdin",
            "stdout",
            "-l",
            LANGUAGE,
            "--psm",
            PAGE_SEGMENTATION_MODE,
            *(PHOTO_OPTIONS if photo else ()),
            "tsv",
            "txt",
        ]
        process = await asyncio.create_subprocess_exec(
            *confined(command, max_memory_bytes=self._max_memory_bytes),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            start_new_session=NEW_SESSION,
        )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(image.png), self._timeout)
        except TimeoutError:
            await kill_process_group(process)
            _log.warning("ocr_fallido", motivo="tiempo_agotado", pagina=image.page_number)
            raise OcrTimeoutError("El OCR ha superado el tiempo máximo.") from None
        except BaseException:
            await kill_process_group(process)
            raise
        if process.returncode != 0:
            # stderr de Tesseract solo trae diagnósticos (idioma ausente, imagen
            # ilegible), nunca el texto reconocido; aun así no se registra.
            missing_language = b"Failed loading language" in stderr
            motivo = "idioma_ausente" if missing_language else "error"
            _log.warning("ocr_fallido", motivo=motivo, pagina=image.page_number)
            raise OcrError("Tesseract no ha podido leer la página.")
        try:
            return parse_tsv_and_text(stdout.decode("utf-8", errors="replace"), image.dpi)
        except ValueError:
            _log.warning("ocr_fallido", motivo="salida_inesperada", pagina=image.page_number)
            raise OcrError("Tesseract ha devuelto una salida inesperada.") from None


def parse_tsv_and_text(output: str, dpi: int) -> RecognizedText:
    """Separa la tabla TSV y el texto de una pasada con ``tsv txt``. ValueError si no cuadra.

    Las cajas del TSV van en píxeles de la imagen; se pasan a puntos PDF con
    los ``dpi`` de la rasterización. La confianza de la página es la media de
    la de sus palabras con texto (columna ``conf``, de 0 a 100; Tesseract da
    -1 a lo que no es una palabra), y 0 si no reconoce ninguna.
    """
    if dpi <= 0:
        raise ValueError("dpi")
    lines = output.split("\n")
    if not lines or lines[0].rstrip("\r") != TSV_HEADER:
        raise ValueError("cabecera")
    words: list[TextWord] = []
    confidences: list[float] = []
    index = 1
    while index < len(lines) and "\t" in lines[index]:
        columns = lines[index].rstrip("\r").split("\t")
        if len(columns) != _TSV_COLUMNS:
            raise ValueError("columnas")
        if columns[0] == _WORD_LEVEL:
            confidence = float(columns[10])
            if confidence >= 0 and columns[11].strip():
                confidences.append(min(confidence, 100.0))
            left, top, width, height = (int(value) for value in columns[6:10])
            scale = _POINTS_PER_INCH / dpi
            word = word_box(
                columns[11],
                left * scale,
                top * scale,
                (left + width) * scale,
                (top + height) * scale,
            )
            if word is not None:
                words.append(word)
        index += 1
    text = "\n".join(lines[index:])
    mean = sum(confidences) / len(confidences) if confidences else 0.0
    return RecognizedText(text, tuple(words), round(mean, 2))
