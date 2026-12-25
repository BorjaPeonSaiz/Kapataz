"""PillowPhotoConverter: las fotos de un documento a PDF, con Pillow y en el proceso aislado.

Usa el mismo proceso aislado que lee los PDF (``sandbox.py``, operación
``photos``), con su memoria (``PdfLimits.max_memory_bytes``) y el tiempo de
``PhotoLimits`` (ADR-010). Si una foto es hostil (bomba de descompresión,
fallo del decodificador), solo cae ese proceso.

Todo rechazo es definitivo (``docs/10`` §2): la ingesta no lo reintenta y borra
las fotos (RF-IN-10). Agotar el tiempo o morir por los límites es una foto no
válida; el usuario puede subirla otra vez.
"""

import base64
import binascii
from collections.abc import Sequence
from dataclasses import asdict

import structlog

from kapataz.application.ports.pdf import PdfLimits
from kapataz.application.ports.photos import (
    PhotoLimits,
    PhotoRejectedError,
    PhotoRejectionReason,
)
from kapataz.infrastructure.pdf.sandbox_client import (
    SandboxCrashedError,
    SandboxOutputError,
    SandboxTimeoutError,
    run_sandbox,
)

_log = structlog.get_logger(__name__)
_PDF_SIGNATURE = b"%PDF-"


class PillowPhotoConverter:
    def __init__(
        self, limits: PhotoLimits | None = None, pdf_limits: PdfLimits | None = None
    ) -> None:
        self._limits = limits or PhotoLimits()
        self._memory = (pdf_limits or PdfLimits()).max_memory_bytes

    @property
    def limits(self) -> PhotoLimits:
        return self._limits

    async def to_pdf(self, photos: Sequence[bytes]) -> bytes:
        limits = self._limits
        if not 1 <= len(photos) <= limits.max_photos or any(
            not photo or len(photo) > limits.max_photo_bytes for photo in photos
        ):
            # La subida ya lo comprueba: aquí solo llega si algo se salta la API.
            raise PhotoRejectedError(PhotoRejectionReason.INVALID)
        request_limits = {**asdict(limits), "max_memory_bytes": self._memory}
        try:
            result = await run_sandbox(
                "photos",
                b"".join(photos),
                request_limits,
                limits.timeout_seconds,
                sizes=[len(photo) for photo in photos],
            )
        except SandboxTimeoutError:
            _log.warning("foto_rechazada", motivo="tiempo_agotado")
            raise PhotoRejectedError(PhotoRejectionReason.INVALID) from None
        except (SandboxCrashedError, SandboxOutputError):
            _log.warning("foto_rechazada", motivo="proceso_terminado")
            raise PhotoRejectedError(PhotoRejectionReason.INVALID) from None
        if "rejected" in result:
            reason = _reason(result["rejected"])
            # Solo el motivo y el nombre de la excepción: nunca nada de la foto.
            _log.info(
                "foto_rechazada", motivo=reason.value, detalle=str(result.get("detail", ""))[:80]
            )
            raise PhotoRejectedError(reason)
        try:
            pdf = base64.b64decode(result["pdf"], validate=True)
        except (KeyError, TypeError, ValueError, binascii.Error):
            raise PhotoRejectedError(PhotoRejectionReason.INVALID) from None
        if not pdf.startswith(_PDF_SIGNATURE):
            raise PhotoRejectedError(PhotoRejectionReason.INVALID)
        return pdf


def _reason(value: object) -> PhotoRejectionReason:
    try:
        return PhotoRejectionReason(str(value))
    except ValueError:
        return PhotoRejectionReason.INVALID
