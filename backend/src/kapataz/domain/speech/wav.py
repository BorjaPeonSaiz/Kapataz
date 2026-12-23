"""El audio que admite el servidor: WAV PCM de 16 bits, 16 kHz y un canal (D2, ADR-011).

El navegador convierte lo que graba y sube un WAV canónico: cabecera de 44
bytes (``RIFF``, ``fmt `` de 16 bytes y ``data``) y las muestras detrás.
Ningún decodificador abre el audio: aquí solo se leen la cabecera, con
``struct`` de la biblioteca estándar, y las longitudes, que tienen que cuadrar
con el tamaño real. Cualquier otra cosa (otro formato, otra frecuencia,
estéreo, trozos de más o longitudes que no cuadran) es ``audio-no-admitido``:
solo sube audio la SPA, y la cabecera exacta es la que ella escribe
(``docs/09-diseno-voz.md`` §7).
"""

import struct
from dataclasses import dataclass, field
from typing import Final

from kapataz.domain.speech.errors import (
    AudioNotSupportedError,
    AudioTooLargeError,
    AudioTooLongError,
    AudioTooShortError,
)

SAMPLE_RATE: Final = 16_000
CHANNELS: Final = 1
SAMPLE_WIDTH: Final = 2
BITS_PER_SAMPLE: Final = SAMPLE_WIDTH * 8
BYTE_RATE: Final = SAMPLE_RATE * CHANNELS * SAMPLE_WIDTH
WAV_HEADER_BYTES: Final = 44
PCM_FORMAT: Final = 1
FMT_CHUNK_BYTES: Final = 16
# D5: de 0,5 a 60 s por grabación. 60 s son 1.920.044 bytes.
MIN_DURATION_MS: Final = 500
MAX_DURATION_MS: Final = 60_000
# Lo que se lee del cuerpo como mucho: 60 s de WAV y holgura (docs/09 §2).
MAX_AUDIO_BYTES: Final = 2 * 1024 * 1024

_HEADER: Final = struct.Struct("<4sI4s4sIHHIIHH4sI")


@dataclass(frozen=True, slots=True)
class WavAudio:
    """Un WAV admitido. ``content`` no sale en el ``repr``: es la voz del usuario."""

    content: bytes = field(repr=False)
    duration_ms: int


def parse_wav(content: bytes) -> WavAudio:
    """El audio, si es un WAV admitido de 0,5 a 60 s; si no, el error de su caso."""
    if len(content) > MAX_AUDIO_BYTES:
        msg = "El audio pasa de 2 MiB."
        raise AudioTooLargeError(msg)
    if len(content) < WAV_HEADER_BYTES:
        msg = "El audio no es un WAV."
        raise AudioNotSupportedError(msg)
    (
        riff,
        riff_size,
        wave,
        fmt,
        fmt_size,
        audio_format,
        channels,
        sample_rate,
        byte_rate,
        block_align,
        bits,
        data,
        data_size,
    ) = _HEADER.unpack_from(content)
    expected = (
        b"RIFF",
        len(content) - 8,
        b"WAVE",
        b"fmt ",
        FMT_CHUNK_BYTES,
        PCM_FORMAT,
        CHANNELS,
        SAMPLE_RATE,
        BYTE_RATE,
        CHANNELS * SAMPLE_WIDTH,
        BITS_PER_SAMPLE,
        b"data",
        len(content) - WAV_HEADER_BYTES,
    )
    found = (
        riff,
        riff_size,
        wave,
        fmt,
        fmt_size,
        audio_format,
        channels,
        sample_rate,
        byte_rate,
        block_align,
        bits,
        data,
        data_size,
    )
    if found != expected or data_size % SAMPLE_WIDTH:
        msg = "El audio no es WAV PCM de 16 bits, 16 kHz y un canal."
        raise AudioNotSupportedError(msg)
    duration_ms = data_size * 1000 // BYTE_RATE
    if duration_ms < MIN_DURATION_MS:
        msg = "La grabación dura menos de 0,5 s."
        raise AudioTooShortError(msg)
    if data_size > MAX_DURATION_MS * BYTE_RATE // 1000:
        msg = "La grabación dura más de 60 s."
        raise AudioTooLongError(msg)
    return WavAudio(content=content, duration_ms=duration_ms)


def wav_bytes(samples: bytes) -> bytes:
    """La cabecera canónica delante de ``samples`` (PCM de 16 bits, 16 kHz, mono).

    La usan las pruebas y ``tools/measure_speech.py`` para fabricar audio
    válido; es la misma cabecera que escribe la SPA.
    """
    header = _HEADER.pack(
        b"RIFF",
        WAV_HEADER_BYTES - 8 + len(samples),
        b"WAVE",
        b"fmt ",
        FMT_CHUNK_BYTES,
        PCM_FORMAT,
        CHANNELS,
        SAMPLE_RATE,
        BYTE_RATE,
        CHANNELS * SAMPLE_WIDTH,
        BITS_PER_SAMPLE,
        b"data",
        len(samples),
    )
    return header + samples
