"""/api/transcriptions: dictar en el chat (RF-VO-01 a RF-VO-03, ADR-011, ``docs/09`` §2).

La SPA sube el audio ya convertido a WAV, recibe un id y pregunta cada
segundo hasta tener el texto, que pone en la caja del chat para que el
usuario lo revise: esta ruta nunca envía nada al chat (RF-VO-02).

- **Subir:** el cuerpo es el WAV (``audio/wav``), de 2 MiB como mucho. El
  límite del cuerpo corta antes de leer si ``Content-Length`` pasa de ahí; si
  no lo trae, se leen como mucho 2 MiB y un byte. Antes de leer nada,
  ``UploadSlotsMiddleware`` comprueba la sesión y pone un máximo de subidas a
  la vez, en total y por cuenta (S9-07): cada una ocupa en memoria hasta unas
  tres veces el audio mientras se lee y se copia. Después, la dependencia
  ``VoiceUser`` vuelve a mirar la sesión y el ritmo por minuto, aún sin leer el
  cuerpo. Las reglas (formato, duración, chat disponible, una en curso y tope
  diario) están en ``StartTranscription``.
- **Consultar y cancelar:** de la cuenta y del usuario de la sesión; una de
  otra cuenta o de otro usuario, ya entregada, cancelada o caducada, responde
  404 sin decir cuál (RN-10).

Los logs llevan el caso de uso y el id; nunca el audio ni el texto (ADR-015).
"""

from typing import TYPE_CHECKING, Annotated, Final
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, Request, Response

from kapataz.api.dependencies import AiUser, CurrentUser, Services
from kapataz.api.errors import problem_openapi_responses
from kapataz.api.schemas.transcriptions import (
    TranscriptionFailureValue,
    TranscriptionOut,
    TranscriptionStatusValue,
)
from kapataz.domain.accounts.model import AuthenticatedUser
from kapataz.domain.speech.errors import AudioTooLargeError
from kapataz.domain.speech.ids import TranscriptionId
from kapataz.domain.speech.transcription import (
    Transcription,
    TranscriptionFailure,
    TranscriptionStatus,
)
from kapataz.domain.speech.wav import MAX_AUDIO_BYTES

if TYPE_CHECKING:
    from kapataz.api.rate_limit import UserRateLimit

router = APIRouter(prefix="/transcriptions", tags=["voz"])

TRANSCRIPTIONS_PATH: Final = "/api/transcriptions"
WAV_MEDIA_TYPE: Final = "audio/wav"
# Ritmo por usuario (D7, T-43): más de lo que dicta una persona en tandas de
# hasta 60 s, pero corta un bucle. Con el cupo gastado, 429 con Retry-After.
MAX_TRANSCRIPTIONS_PER_MINUTE: Final = 6
# Subidas de audio leyendo el cuerpo a la vez (S9-07, ``UploadSlotsMiddleware``):
# unos 6 MiB de pico cada una. Por cuenta, dos: cada usuario tiene una en curso
# como mucho, y la demostración gasta los huecos de la cuenta que paga.
MAX_CONCURRENT_AUDIO_UPLOADS: Final = 4
MAX_CONCURRENT_AUDIO_UPLOADS_PER_ACCOUNT: Final = 2
# Lo que espera una subida su hueco antes del 429: 2 MiB se leen en menos.
AUDIO_UPLOAD_SLOT_WAIT_SECONDS: Final = 5.0

_log = structlog.get_logger(__name__)

_NOT_FOUND = (
    "404 `/problemas/transcripcion-no-encontrada`: no existe, es de otra cuenta o de otro "
    "usuario, ya se entregó, se canceló o tiene más de 15 minutos."
)


def _bind(use_case: str, transcription_id: UUID | None = None) -> None:
    structlog.contextvars.bind_contextvars(use_case=use_case)
    if transcription_id is not None:
        structlog.contextvars.bind_contextvars(transcription_id=str(transcription_id))


async def get_voice_user(request: Request, user: AiUser) -> AuthenticatedUser:
    """El usuario que sube un audio, dentro de su ritmo por minuto."""
    limit: UserRateLimit = request.app.state.voice_limit
    limit.take(user.user_id)
    return user


VoiceUser = Annotated[AuthenticatedUser, Depends(get_voice_user)]


_STATUS_OUT: Final[dict[TranscriptionStatus, TranscriptionStatusValue]] = {
    TranscriptionStatus.QUEUED: "queued",
    TranscriptionStatus.RUNNING: "running",
    TranscriptionStatus.DONE: "done",
    TranscriptionStatus.FAILED: "failed",
}
_FAILURE_OUT: Final[dict[TranscriptionFailure, TranscriptionFailureValue]] = {
    TranscriptionFailure.NOT_UNDERSTOOD: "no-se-ha-entendido",
    TranscriptionFailure.FAILED: "fallo-de-transcripcion",
}


def transcription_out(transcription: Transcription) -> TranscriptionOut:
    """Una cancelada nunca llega aquí: los casos de uso responden 404."""
    status = transcription.status
    return TranscriptionOut(
        id=transcription.id,
        status=_STATUS_OUT[status],
        text=transcription.text if status is TranscriptionStatus.DONE else None,
        code=None if transcription.failure is None else _FAILURE_OUT[transcription.failure],
    )


async def _read_audio(request: Request) -> bytes:
    """El cuerpo, sin pasar de 2 MiB y un byte: lo demás ni se lee.

    Defensa en profundidad: con ``BodySizeLimitMiddleware`` delante, este corte
    no debería saltar nunca; queda por si la ruta se monta sin él. ``parse_wav``
    lo vuelve a mirar porque es la regla del dominio, también para el worker.
    """
    content = bytearray()
    async for chunk in request.stream():
        content.extend(chunk)
        if len(content) > MAX_AUDIO_BYTES:
            msg = "El audio pasa de 2 MiB."
            raise AudioTooLargeError(msg)
    return bytes(content)


@router.post(
    "",
    status_code=202,
    response_model=TranscriptionOut,
    summary="Sube un audio dictado y encola su transcripción",
    description=(
        "El cuerpo es el audio, `audio/wav`: PCM de 16 bits, 16 kHz y un canal, con la "
        "cabecera canónica de 44 bytes, de 0,5 a 60 s y de 2 MiB como mucho. Responde 202 con "
        "el id y `queued`; la SPA consulta `GET /api/transcriptions/{id}` cada segundo. "
        "415 `/problemas/audio-no-admitido`: no es ese WAV. 413 "
        "`/problemas/audio-demasiado-grande`. 422 `/problemas/audio-demasiado-largo` o "
        "`/problemas/audio-demasiado-corto`. 409 `/problemas/transcripcion-en-curso`: el "
        "usuario ya tiene una en cola o en curso. 409 `/problemas/asistente-no-disponible` "
        "(`AssistantUnavailableProblem`): sin chat no se transcribe. 429 "
        "`/problemas/limite-de-voz-alcanzado` (`VoiceDailyLimitProblem`): tope diario de audio "
        "de la cuenta. 429 `/problemas/demasiadas-peticiones` con `Retry-After`: más de "
        f"{MAX_TRANSCRIPTIONS_PER_MINUTE} subidas por minuto, o demasiadas a la vez. 503 "
        "`/problemas/voz-ocupada` con `Retry-After`: no queda sitio para más audio en cola."
    ),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {WAV_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}},
        }
    },
    responses=problem_openapi_responses(
        401,
        403,
        409,
        413,
        415,
        422,
        429,
        503,
        extended={409: "AssistantUnavailableProblem", 429: "VoiceDailyLimitProblem"},
    ),
)
async def start_transcription(
    request: Request, user: VoiceUser, services: Services
) -> TranscriptionOut:
    _bind("start_transcription")
    content = await _read_audio(request)
    transcription = await services.start_transcription.execute(user, content)
    _log.info(
        "transcripcion_encolada",
        transcription_id=str(transcription.id),
        duracion_ms=transcription.duration_ms,
    )
    return transcription_out(transcription)


@router.get(
    "/{transcription_id}",
    response_model=TranscriptionOut,
    summary="Estado de una transcripción; el texto se entrega una sola vez",
    description=(
        "`queued` o `running` mientras espera; `done` con `text` o `failed` con `code`. Al "
        f"responder `done` o `failed` el texto se borra del servidor (RF-VO-03). {_NOT_FOUND}"
    ),
    responses=problem_openapi_responses(401, 404, 422),
)
async def get_transcription(
    transcription_id: UUID, user: CurrentUser, services: Services
) -> TranscriptionOut:
    _bind("get_transcription", transcription_id)
    transcription = await services.get_transcription.execute(
        user, TranscriptionId(transcription_id)
    )
    return transcription_out(transcription)


@router.delete(
    "/{transcription_id}",
    status_code=204,
    summary="Cancela una transcripción en cola o en curso",
    description=(
        "En cola, no se transcribe; en curso, el resultado se descarta. Libera al momento el "
        "hueco de «una en curso por usuario». Si ya había terminado, se descarta su texto. "
        f"{_NOT_FOUND}"
    ),
    responses=problem_openapi_responses(401, 403, 404, 422),
)
async def cancel_transcription(
    transcription_id: UUID, user: CurrentUser, services: Services
) -> Response:
    _bind("cancel_transcription", transcription_id)
    await services.cancel_transcription.execute(user, TranscriptionId(transcription_id))
    return Response(status_code=204)
