"""El servidor solo admite WAV PCM de 16 bits, 16 kHz y un canal, de 0,5 a 60 s (D2, ADR-011).

La cabecera se lee con ``struct``, sin abrir el audio con ningún decodificador,
y sus longitudes tienen que cuadrar con lo que llega.
"""

import struct

import pytest

from kapataz.domain.speech.errors import (
    AudioNotSupportedError,
    AudioTooLargeError,
    AudioTooLongError,
    AudioTooShortError,
)
from kapataz.domain.speech.wav import (
    BYTE_RATE,
    MAX_AUDIO_BYTES,
    WAV_HEADER_BYTES,
    parse_wav,
    wav_bytes,
)

pytestmark = [pytest.mark.req("RF-VO-02"), pytest.mark.owasp("LLM10")]


def _seconds(seconds: float) -> bytes:
    return wav_bytes(b"\x00\x00" * round(seconds * 16_000))


def _patched(content: bytes, offset: int, fmt: str, value: object) -> bytes:
    patched = bytearray(content)
    struct.pack_into(fmt, patched, offset, value)
    return bytes(patched)


def test_un_wav_canonico_se_admite_con_su_duracion():
    audio = parse_wav(_seconds(2.5))

    assert audio.duration_ms == 2500
    assert len(audio.content) == WAV_HEADER_BYTES + 2 * 40_000


def test_el_repr_no_lleva_el_audio():
    assert "content" not in repr(parse_wav(_seconds(1)))


@pytest.mark.parametrize("seconds", [0.5, 60])
def test_los_extremos_de_la_duracion_se_admiten(seconds):
    assert parse_wav(_seconds(seconds)).duration_ms == seconds * 1000


def test_sesenta_segundos_caben_en_el_tope_del_cuerpo():
    assert len(_seconds(60)) == 1_920_044 < MAX_AUDIO_BYTES


def test_menos_de_medio_segundo_es_demasiado_corto():
    with pytest.raises(AudioTooShortError):
        parse_wav(wav_bytes(b"\x00\x00" * 7_999))


def test_mas_de_sesenta_segundos_es_demasiado_largo():
    with pytest.raises(AudioTooLongError):
        parse_wav(wav_bytes(b"\x00\x00" * (60 * 16_000 + 1)))


def test_mas_de_dos_mib_es_demasiado_grande_sin_mirar_la_cabecera():
    with pytest.raises(AudioTooLargeError):
        parse_wav(b"x" * (MAX_AUDIO_BYTES + 1))


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"RIFF",
        b"\x1aE\xdf\xa3" + b"\x00" * 100,  # WebM (EBML)
        b"ID3\x04" + b"\x00" * 100,  # MP3
        b"\x00\x00\x00\x18ftypM4A " + b"\x00" * 100,  # MP4 con AAC
    ],
    ids=["vacio", "cabecera-cortada", "webm", "mp3", "mp4"],
)
def test_otros_formatos_no_se_admiten(content):
    with pytest.raises(AudioNotSupportedError):
        parse_wav(content)


@pytest.mark.parametrize(
    ("offset", "fmt", "value"),
    [
        (4, "<I", 0),  # tamaño RIFF que no cuadra
        (8, "<4s", b"AVI "),
        (16, "<I", 18),  # «fmt » con extensión
        (20, "<H", 3),  # coma flotante
        (22, "<H", 2),  # estéreo
        (24, "<I", 44_100),
        (28, "<I", BYTE_RATE * 2),
        (32, "<H", 4),
        (34, "<H", 8),
        (36, "<4s", b"LIST"),
        (40, "<I", 10),  # datos que no cuadran con lo que llega
    ],
    ids=[
        "riff",
        "wave",
        "fmt",
        "formato",
        "canales",
        "frecuencia",
        "bytes-por-segundo",
        "alineacion",
        "bits",
        "data",
        "longitud",
    ],
)
def test_una_cabecera_que_no_es_la_canonica_no_se_admite(offset, fmt, value):
    with pytest.raises(AudioNotSupportedError):
        parse_wav(_patched(_seconds(1), offset, fmt, value))


def test_bytes_de_mas_al_final_no_se_admiten():
    with pytest.raises(AudioNotSupportedError):
        parse_wav(_seconds(1) + b"\x00\x00")


def test_una_muestra_partida_no_se_admite():
    content = _seconds(1) + b"\x00"
    content = _patched(content, 4, "<I", len(content) - 8)
    content = _patched(content, 40, "<I", len(content) - WAV_HEADER_BYTES)
    with pytest.raises(AudioNotSupportedError):
        parse_wav(content)
