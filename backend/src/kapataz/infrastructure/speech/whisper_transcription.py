"""FasterWhisper: Whisper con faster-whisper (CTranslate2, int8, CPU) en kapataz-voz (ADR-011).

Es el único sitio que importa ``faster_whisper`` (import-linter). Reglas
(propuesta 03, D1, D8, D10 y §6):

- **Huella antes de cargar** (LLM03): ``verify_whisper_files`` comprueba cada
  fichero contra ``pinned_models.toml``. Si falta uno o no coincide, no se
  carga y ``kapataz-voz`` no arranca. Se carga desde su carpeta, sin red: nunca
  se descarga nada.
- **Cargado al arrancar** ``kapataz-voz``, no en la primera petición: el
  primer usuario no paga la carga. ``faster_whisper`` se importa al cargar el
  modelo, así que la api, que monta el mismo ``bootstrap``, no lo importa.
- **Sin decodificador:** el audio ya es un WAV canónico de 16 kHz, un canal y
  16 bits (``domain.speech.wav``). Las muestras se pasan a ``float32`` con
  numpy y faster-whisper no abre el fichero con PyAV/FFmpeg (A-06).
- **Opciones:** idioma ``es``; el vocabulario de oficio como prompt inicial
  (RF-VO-04); filtro de silencios (VAD); sin condicionar cada trozo en el
  anterior, que propaga las alucinaciones; int8; tantos hilos como CPU tenga
  el contenedor (``VOICE_CPU_THREADS``).
- **El prompt cabe entero** (D8): faster-whisper se queda con los últimos 223
  tokens del prompt inicial y corta el principio sin avisar.
  ``require_prompt_fits`` lo cuenta con el tokenizador del modelo y se niega
  a arrancar si no cabe.
- **Un hilo propio y cancelable:** la transcripción corre en un ejecutor de un
  solo hilo. El tiempo máximo del caso de uso (``asyncio.timeout``) cancela la
  espera, no el hilo, que no se puede parar: al cancelarla se marca una señal
  que el hilo mira entre un trozo de audio y el siguiente, así que deja de
  gastar CPU en cuanto termina el trozo en curso. La siguiente transcripción
  espera a que el hilo quede libre, sin competir por la CPU.
- **Sin datos en logs:** ni el texto ni el mensaje de un fallo, que podría
  citarlo; solo el tipo de error. Los logs de faster-whisper solo llevan
  duraciones.
"""

import asyncio
import os
import threading
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Final, Protocol

import numpy as np
import numpy.typing as npt
import structlog

from kapataz.application.ports.speech import TranscriptionFailedError
from kapataz.domain.speech.wav import WAV_HEADER_BYTES, WavAudio
from kapataz.infrastructure.speech.pinning import (
    PinnedWhisperModel,
    load_pinned_whisper_models,
    verify_whisper_files,
)

_log = structlog.get_logger(__name__)

LANGUAGE: Final = "es"
COMPUTE_TYPE: Final = "int8"
# El de faster-whisper. La evaluación (docs/04 §4.6) lo anota con cada modelo.
DEFAULT_BEAM_SIZE: Final = 5
# faster-whisper guarda del prompt inicial los últimos ``448 // 2 - 1`` tokens.
MAX_PROMPT_TOKENS: Final = 223
_PCM16_SCALE: Final = 32768.0

Samples = npt.NDArray[np.float32]


class _Segment(Protocol):
    @property
    def text(self) -> str: ...


class WhisperEngine(Protocol):
    """Lo que se usa de ``faster_whisper.WhisperModel``; las pruebas lo sustituyen."""

    def transcribe(self, audio: Samples, **options: Any) -> tuple[Iterable[_Segment], Any]: ...  # noqa: ANN401 - la firma de faster-whisper


class TranscriptionCancelledError(Exception):
    """El caso de uso dejó de esperar: el hilo para al terminar el trozo en curso."""


def wav_samples(audio: WavAudio) -> Samples:
    """Las muestras del WAV canónico en ``float32`` de -1 a 1, como las espera Whisper."""
    pcm = np.frombuffer(audio.content, dtype="<i2", offset=WAV_HEADER_BYTES)
    return pcm.astype(np.float32) / np.float32(_PCM16_SCALE)


class FasterWhisper:
    """``TranscriptionPort`` con un modelo de Whisper ya cargado."""

    def __init__(
        self,
        engine: WhisperEngine,
        count_tokens: Callable[[str], int],
        *,
        beam_size: int = DEFAULT_BEAM_SIZE,
    ) -> None:
        if beam_size < 1:
            msg = "beam_size es positivo."
            raise ValueError(msg)
        self._engine = engine
        self._count_tokens = count_tokens
        self._beam_size = beam_size
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="whisper")

    @classmethod
    def from_pinned(
        cls,
        name: str,
        models_dir: Path,
        *,
        cpu_threads: int,
        beam_size: int = DEFAULT_BEAM_SIZE,
    ) -> "FasterWhisper":
        """Carga el modelo ``name`` de ``pinned_models.toml`` tras comprobar su huella.

        ``ValueError`` si no está fijado; ``SpeechModelUnavailableError`` si
        falta un fichero o no es el fijado.
        """
        pinned = load_pinned_whisper_models().get(name)
        if pinned is None:
            msg = f"{name} no es ningún modelo de Whisper fijado."
            raise ValueError(msg)
        return cls.load(pinned, models_dir, cpu_threads=cpu_threads, beam_size=beam_size)

    @classmethod
    def load(
        cls,
        pinned: PinnedWhisperModel,
        models_dir: Path,
        *,
        cpu_threads: int,
        beam_size: int = DEFAULT_BEAM_SIZE,
    ) -> "FasterWhisper":
        if cpu_threads < 1:
            msg = "cpu_threads es positivo."
            raise ValueError(msg)
        directory = verify_whisper_files(pinned, models_dir)
        # Antes de importar faster-whisper, que trae huggingface_hub, tokenizers y
        # onnxruntime (el VAD) y leen el entorno al cargarse. Sin red y sin telemetría.
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
        os.environ["TOKENIZERS_PARALLELISM"] = "false"
        os.environ["ORT_DISABLE_TELEMETRY"] = "1"
        from faster_whisper import WhisperModel  # noqa: PLC0415 - carga pesada, solo en kapataz-voz

        model = WhisperModel(
            str(directory),
            device="cpu",
            compute_type=COMPUTE_TYPE,
            cpu_threads=cpu_threads,
            num_workers=1,
            local_files_only=True,
        )
        tokenizer = model.hf_tokenizer

        def count_tokens(text: str) -> int:
            return len(tokenizer.encode(text, add_special_tokens=False).ids)

        return cls(model, count_tokens, beam_size=beam_size)

    def prompt_tokens(self, prompt: str) -> int:
        """Tokens del prompt inicial, como lo codifica faster-whisper (con un espacio delante)."""
        return self._count_tokens(" " + prompt.strip())

    def require_prompt_fits(self, prompt: str) -> None:
        """``ValueError`` si faster-whisper cortaría el prompt inicial (D8)."""
        tokens = self.prompt_tokens(prompt)
        if tokens > MAX_PROMPT_TOKENS:
            msg = (
                f"El vocabulario de oficio ocupa {tokens} tokens y Whisper solo usa "
                f"{MAX_PROMPT_TOKENS}: el principio se perdería."
            )
            raise ValueError(msg)

    async def transcribe(self, audio: WavAudio, *, prompt: str) -> str:
        stop = threading.Event()
        loop = asyncio.get_running_loop()
        try:
            return await loop.run_in_executor(
                self._executor, self._transcribe, wav_samples(audio), prompt, stop
            )
        except asyncio.CancelledError:
            stop.set()
            raise
        except Exception as error:  # noqa: BLE001 - el puerto solo lanza TranscriptionFailedError
            _log.warning("whisper_failed", error_type=type(error).__name__)
            msg = "Whisper no ha podido transcribir el audio."
            raise TranscriptionFailedError(msg) from None

    def _transcribe(self, samples: Samples, prompt: str, stop: threading.Event) -> str:
        if stop.is_set():
            msg = "Transcripción cancelada."
            raise TranscriptionCancelledError(msg)
        segments, _info = self._engine.transcribe(
            samples,
            language=LANGUAGE,
            # Un prompt vacío es «sin prompt»: con "", faster-whisper metería un
            # espacio como contexto. Solo lo usa la evaluación (docs/04 §4.6).
            initial_prompt=prompt if prompt.strip() else None,
            vad_filter=True,
            condition_on_previous_text=False,
            beam_size=self._beam_size,
        )
        parts: list[str] = []
        # El generador decodifica un trozo en cada vuelta: entre uno y otro se
        # mira si el caso de uso ha dejado de esperar.
        for segment in segments:
            if stop.is_set():
                msg = "Transcripción cancelada."
                raise TranscriptionCancelledError(msg)
            parts.append(segment.text.strip())
        return " ".join(part for part in parts if part)
