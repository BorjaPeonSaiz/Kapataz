"""FasterWhisper con un motor sustituido: opciones, texto, fallos y cancelación (RF-VO-02, ADR-011).

El modelo real se prueba aparte, solo si está en local
(``tests/security/test_llm03_huella_modelos_whisper.py``).
"""

import asyncio
import json
import struct
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import numpy as np
import pytest

from kapataz.application.ports.speech import TranscriptionFailedError
from kapataz.domain.speech.wav import WavAudio, parse_wav, wav_bytes
from kapataz.infrastructure.speech.whisper_transcription import (
    MAX_PROMPT_TOKENS,
    FasterWhisper,
    wav_samples,
)

pytestmark = pytest.mark.req("RF-VO-02")

PROMPT = "Presupuesto de reforma: diferencial, rozas."


@dataclass(frozen=True)
class _Segment:
    text: str


class _Engine:
    def __init__(self, texts: tuple[str, ...] = (), error: Exception | None = None) -> None:
        self.texts = texts
        self.error = error
        self.calls: list[dict[str, Any]] = []
        self.samples: list[np.ndarray] = []

    def transcribe(self, audio, **options):
        self.calls.append(options)
        self.samples.append(audio)
        if self.error is not None:
            raise self.error
        return (_Segment(text) for text in self.texts), None


def _audio(samples: tuple[int, ...] = (0,) * 8_000) -> WavAudio:
    return parse_wav(wav_bytes(struct.pack(f"<{len(samples)}h", *samples)))


def _whisper(engine: Any, tokens: int = 10) -> FasterWhisper:
    return FasterWhisper(engine, lambda _text: tokens)


def test_las_muestras_salen_del_wav_sin_cabecera_y_en_float():
    samples = wav_samples(_audio((0, 16_384, -32_768, 32_767) * 2_000))

    assert samples.dtype == np.float32
    assert samples.shape == (8_000,)
    assert samples[:4].tolist() == [0.0, 0.5, -1.0, pytest.approx(32_767 / 32_768)]


@pytest.mark.req("RF-VO-04")
def test_transcribe_en_espanol_con_el_vocabulario_y_sin_arrastrar_el_trozo_anterior():
    engine = _Engine((" Tres puntos de luz.", "  ", " Y dos enchufes. "))

    text = asyncio.run(_whisper(engine).transcribe(_audio(), prompt=PROMPT))

    assert text == "Tres puntos de luz. Y dos enchufes."
    assert engine.calls == [
        {
            "language": "es",
            "initial_prompt": PROMPT,
            "vad_filter": True,
            "condition_on_previous_text": False,
            "beam_size": 5,
        }
    ]
    assert engine.samples[0].dtype == np.float32


@pytest.mark.req("RF-VO-04")
def test_un_prompt_vacio_es_transcribir_sin_prompt():
    engine = _Engine((" Hola.",))

    asyncio.run(_whisper(engine).transcribe(_audio(), prompt="  "))

    assert engine.calls[0]["initial_prompt"] is None


def test_sin_voz_devuelve_texto_vacio():
    assert asyncio.run(_whisper(_Engine()).transcribe(_audio(), prompt=PROMPT)) == ""


@pytest.mark.req("RF-VO-03")
def test_un_fallo_del_motor_es_un_fallo_de_transcripcion_sin_su_mensaje(captured_logs):
    engine = _Engine(error=RuntimeError("Ana Gil, calle Mayor 3"))

    with pytest.raises(TranscriptionFailedError) as raised:
        asyncio.run(_whisper(engine).transcribe(_audio(), prompt=PROMPT))

    assert "Ana Gil" not in str(raised.value)
    assert raised.value.__cause__ is None
    [record] = [json.loads(line) for line in captured_logs.getvalue().splitlines()]
    assert record["event"] == "whisper_failed"
    assert record["error_type"] == "RuntimeError"
    assert "Ana Gil" not in captured_logs.getvalue()


class _SlowEngine:
    """Un trozo por vuelta del generador; cada uno espera a que la prueba lo suelte."""

    def __init__(self) -> None:
        self.produced = 0
        self.release = threading.Event()
        self.first_started = threading.Event()

    def transcribe(self, audio, **options):
        del audio, options
        return self._segments(), None

    def _segments(self) -> Iterator[_Segment]:
        for index in range(100):
            self.first_started.set()
            self.release.wait(timeout=5)
            self.produced += 1
            yield _Segment(f"trozo {index}")


def test_al_cancelar_la_espera_el_hilo_para_al_terminar_el_trozo_en_curso():
    engine = _SlowEngine()
    whisper = _whisper(engine)

    async def scenario() -> None:
        task = asyncio.create_task(whisper.transcribe(_audio(), prompt=PROMPT))
        assert await asyncio.to_thread(engine.first_started.wait, 5)
        # Lo que hace asyncio.timeout en el caso de uso al agotarse el tiempo.
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    engine.release.set()
    # La siguiente transcripción espera a que el hilo quede libre, que es en
    # cuanto termina el trozo en curso: no decodifica los 100.
    engine.transcribe = lambda *_args, **_options: (iter(()), None)  # type: ignore[method-assign]
    assert asyncio.run(whisper.transcribe(_audio(), prompt=PROMPT)) == ""
    assert engine.produced == 1


@pytest.mark.req("RF-VO-04")
def test_el_prompt_se_cuenta_como_lo_codifica_faster_whisper():
    seen: list[str] = []

    def count(text: str) -> int:
        seen.append(text)
        return 7

    whisper = FasterWhisper(_Engine(), count)

    assert whisper.prompt_tokens("  rozas, solera ") == 7
    assert seen == [" rozas, solera"]


@pytest.mark.req("RF-VO-04")
def test_un_vocabulario_que_no_cabe_no_arranca():
    _whisper(_Engine(), tokens=MAX_PROMPT_TOKENS).require_prompt_fits(PROMPT)

    with pytest.raises(ValueError, match=r"224 tokens.*223"):
        _whisper(_Engine(), tokens=MAX_PROMPT_TOKENS + 1).require_prompt_fits(PROMPT)


def test_beam_size_positivo():
    with pytest.raises(ValueError, match="beam_size"):
        FasterWhisper(_Engine(), lambda _text: 1, beam_size=0)


def test_un_modelo_que_no_esta_fijado_no_se_carga(tmp_path):
    with pytest.raises(ValueError, match="fijado"):
        FasterWhisper.from_pinned("medium", tmp_path, cpu_threads=1)


def test_los_hilos_son_positivos(tmp_path):
    with pytest.raises(ValueError, match="cpu_threads"):
        FasterWhisper.from_pinned("base", tmp_path, cpu_threads=0)
