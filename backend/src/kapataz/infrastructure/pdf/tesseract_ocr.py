"""TesseractOcr: OCR en español con el binario de Tesseract de la imagen (ADR-010).

Se llama al binario directamente, sin envoltorio de Python: la imagen entra por
la entrada estándar y el texto sale por la salida estándar, sin ficheros
temporales (el contenedor es de solo lectura y /tmp es pequeño). Cada página
tiene un tiempo máximo y el proceso se mata al agotarlo.

La imagen la produce ``PdfPlumberReader`` con un tope de píxeles, así que la
memoria de Tesseract también está acotada.
"""

import asyncio
import os
import shutil

import structlog

from kapataz.application.ports.pdf import OcrError, PageImage

_log = structlog.get_logger(__name__)

LANGUAGE = "spa"
# Segmentación automática de la página sin detección de orientación: el modo
# por defecto de Tesseract, explícito para que no cambie entre versiones.
PAGE_SEGMENTATION_MODE = "3"
# Lo único que necesita Tesseract del entorno (SYSTEMROOT, solo en Windows).
_INHERITED_ENV = ("PATH", "TESSDATA_PREFIX", "SYSTEMROOT", "LANG", "LC_ALL")


class TesseractOcr:
    def __init__(self, *, timeout_seconds: float = 60.0, binary: str | None = None) -> None:
        self._timeout = timeout_seconds
        self._binary = binary or shutil.which("tesseract")

    @property
    def available(self) -> bool:
        return self._binary is not None

    async def recognize(self, image: PageImage) -> str:
        if self._binary is None:
            raise OcrError("Tesseract no está instalado.")
        # Un hilo por proceso: el worker tiene una CPU (docker-compose.yml) y
        # varios hilos de OpenMP solo compiten entre sí.
        # Entorno mínimo: el proceso hijo no hereda los secretos de la app.
        env = {name: os.environ[name] for name in _INHERITED_ENV if name in os.environ}
        env["OMP_THREAD_LIMIT"] = "1"
        process = await asyncio.create_subprocess_exec(
            self._binary,
            "stdin",
            "stdout",
            "-l",
            LANGUAGE,
            "--psm",
            PAGE_SEGMENTATION_MODE,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(image.png), self._timeout)
        except TimeoutError:
            process.kill()
            await process.wait()
            _log.warning("ocr_fallido", motivo="tiempo_agotado", pagina=image.page_number)
            raise OcrError("El OCR ha superado el tiempo máximo.") from None
        except BaseException:
            if process.returncode is None:
                process.kill()
                await process.wait()
            raise
        if process.returncode != 0:
            # stderr de Tesseract solo trae diagnósticos (idioma ausente, imagen
            # ilegible), nunca el texto reconocido; aun así no se registra.
            missing_language = b"Failed loading language" in stderr
            motivo = "idioma_ausente" if missing_language else "error"
            _log.warning("ocr_fallido", motivo=motivo, pagina=image.page_number)
            raise OcrError("Tesseract no ha podido leer la página.")
        return stdout.decode("utf-8", errors="replace")
