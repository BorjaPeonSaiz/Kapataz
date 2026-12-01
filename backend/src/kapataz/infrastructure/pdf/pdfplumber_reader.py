"""PdfPlumberReader: texto con pdfplumber y rasterización con pypdfium2, en un proceso aislado.

Cada lectura lanza ``kapataz.infrastructure.pdf.sandbox`` en un proceso nuevo
con límites de tiempo y de memoria (T-42). Arrancarlo cuesta unas décimas de
segundo, poco frente a los 30 s de RNF-05, y a cambio un PDF hostil no puede
bloquear ni tumbar el worker. El proceso va en un grupo propio y, al agotar el
tiempo o al cancelar, se mata el grupo entero (``untrusted_process.py``).
"""

import asyncio
import base64
import binascii
import json
import math
import os
import sys
from collections.abc import Sequence
from dataclasses import asdict
from typing import Any

import structlog

from kapataz.application.ports.pdf import (
    PageImage,
    PdfLimits,
    PdfMetadata,
    PdfPageText,
    PdfRejectedError,
    PdfRejectionReason,
    PdfText,
    TextWord,
)
from kapataz.infrastructure.pdf.untrusted_process import NEW_SESSION, kill_process_group
from kapataz.infrastructure.pdf.words import word_box

_log = structlog.get_logger(__name__)

SANDBOX_MODULE = "kapataz.infrastructure.pdf.sandbox"
# La cabecera %PDF- puede ir precedida de basura; los lectores la buscan en el
# primer KiB, como pdfminer y PDFium.
_HEADER_WINDOW = 1024
# Entorno mínimo del proceso aislado: no hereda los secretos de la app (clave
# de la API de Claude, de sesión...). SYSTEMROOT lo necesita Python en Windows.
_INHERITED_ENV = ("PATH", "SYSTEMROOT", "LANG", "LC_ALL")


class PdfPlumberReader:
    def __init__(self, limits: PdfLimits | None = None) -> None:
        self._limits = limits or PdfLimits()

    @property
    def limits(self) -> PdfLimits:
        return self._limits

    async def read_text(self, data: bytes) -> PdfText:
        self._check_bytes(data)
        result = await self._run("text", data, self._limits.read_timeout_seconds, [])
        try:
            pages = tuple(
                PdfPageText(
                    number=int(page["number"]),
                    text=str(page["text"]),
                    needs_ocr=bool(page["needs_ocr"]),
                    words=_parse_words(page.get("words", [])),
                )
                for page in result["pages"]
            )
            metadata = _parse_metadata(result.get("metadata"))
        except (KeyError, TypeError, ValueError):
            raise PdfRejectedError(PdfRejectionReason.MALFORMED) from None
        return PdfText(pages, metadata)

    async def render_pages(self, data: bytes, page_numbers: Sequence[int]) -> tuple[PageImage, ...]:
        if not page_numbers:
            return ()
        self._check_bytes(data)
        result = await self._run(
            "render", data, self._limits.render_timeout_seconds, list(page_numbers)
        )
        try:
            return tuple(
                PageImage(
                    page_number=int(image["page_number"]),
                    png=base64.b64decode(image["png"], validate=True),
                    dpi=int(image["dpi"]),
                )
                for image in result["images"]
            )
        except (KeyError, TypeError, ValueError, binascii.Error):
            raise PdfRejectedError(PdfRejectionReason.MALFORMED) from None

    def _check_bytes(self, data: bytes) -> None:
        if len(data) > self._limits.max_bytes:
            raise PdfRejectedError(PdfRejectionReason.TOO_LARGE)
        if b"%PDF-" not in data[:_HEADER_WINDOW]:
            raise PdfRejectedError(PdfRejectionReason.NOT_A_PDF)

    async def _run(
        self, operation: str, data: bytes, limit_seconds: float, pages: list[int]
    ) -> dict[str, Any]:
        limits = asdict(self._limits)
        # El tiempo de CPU es un tope de respaldo del de reloj, que es el que manda.
        limits["cpu_seconds"] = math.ceil(limit_seconds) + 1
        request = json.dumps({"limits": limits, "pages": pages})
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-m",
            SANDBOX_MODULE,
            operation,
            request,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={name: os.environ[name] for name in _INHERITED_ENV if name in os.environ},
            start_new_session=NEW_SESSION,
        )
        try:
            stdout, _ = await asyncio.wait_for(process.communicate(data), limit_seconds)
        except TimeoutError:
            await kill_process_group(process)
            _log.warning("pdf_rechazado", motivo="tiempo_agotado")
            raise PdfRejectedError(PdfRejectionReason.TOO_COMPLEX) from None
        except BaseException:
            # Cancelación de la tarea: ni el proceso ni nada de su grupo se
            # quedan huérfanos.
            await kill_process_group(process)
            raise
        if process.returncode != 0 or not stdout:
            # Muerto por RLIMIT_CPU, por falta de memoria al arrancar o por el
            # sistema: el PDF ha agotado los recursos.
            _log.warning("pdf_rechazado", motivo="proceso_terminado")
            raise PdfRejectedError(PdfRejectionReason.TOO_COMPLEX)
        try:
            result = json.loads(stdout)
        except ValueError:
            raise PdfRejectedError(PdfRejectionReason.MALFORMED) from None
        if not isinstance(result, dict):
            raise PdfRejectedError(PdfRejectionReason.MALFORMED)
        if "rejected" in result:
            reason = _parse_reason(result["rejected"])
            # Solo el motivo y el nombre de la excepción: nunca contenido del PDF.
            _log.info(
                "pdf_rechazado", motivo=reason.value, detalle=str(result.get("detail", ""))[:80]
            )
            raise PdfRejectedError(reason)
        return result


def _parse_words(raw: object) -> tuple[TextWord, ...]:
    if not isinstance(raw, list):
        raise TypeError("words")
    words = (
        word_box(str(text), float(x0), float(top), float(x1), float(bottom))
        for text, x0, top, x1, bottom in raw
    )
    return tuple(word for word in words if word is not None)


def _parse_metadata(raw: object) -> PdfMetadata:
    if raw is None:
        return PdfMetadata()
    if not isinstance(raw, dict):
        raise TypeError("metadata")
    info = tuple((str(key), str(value)) for key, value in raw.get("info", []))
    return PdfMetadata(
        info=info, xmp=str(raw.get("xmp", "")), truncated=bool(raw.get("truncated", False))
    )


def _parse_reason(value: object) -> PdfRejectionReason:
    try:
        return PdfRejectionReason(str(value))
    except ValueError:
        return PdfRejectionReason.MALFORMED
