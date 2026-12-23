"""Evaluación de la transcripción con faster-whisper (docs/04-evaluacion-ia.md §4.6).

Uso, desde ``backend/``, con las grabaciones de Borja en ``evals/speech/audio/``
(solo en local) y los modelos en ``models/speech/<directory>/``::

    uv run python tools/measure_speech.py --model base --model small \\
        --model large-v3-turbo --threads 1 --threads 2
    # unas pocas, para probar:
    uv run python tools/measure_speech.py --model base --only frase-01 --only frase-37

Qué hace, por cada modelo y cada número de hilos:

1. Comprueba la huella de ``references.json`` con ``manifest.json`` y anota la
   SHA-256 de cada grabación. Las convierte, en memoria, a WAV canónico de
   16 kHz y un canal, como el navegador. La conversión usa PyAV solo aquí y
   sobre audio propio: la app nunca abre audio con PyAV (A-06).
2. Carga el modelo con ``FasterWhisper.from_pinned`` (huella antes de cargar,
   int8, sin red) y comprueba que el vocabulario de oficio cabe en el prompt.
3. Transcribe todas las grabaciones con el vocabulario como prompt inicial y
   sin él (RF-VO-04), ``--repeat`` veces (2 por defecto: la segunda comprueba
   que da lo mismo). Por el mismo adaptador que ``RunTranscription``, con su
   mismo tratamiento del resultado (``classify_transcript``): el texto sin
   espacios de los lados; vacío o una alucinación conocida es «no se ha
   entendido», y más largo que un mensaje del chat, un fallo. Sin la base de
   datos, el tmpfs ni el tiempo máximo: el tiempo se anota aparte.
4. Calcula el WER del corpus (con y sin pasar las cifras a letra), por
   condición y por grabación, y el acierto en vocabulario de oficio
   (``speech_metrics``).
5. Mide el tiempo de cada transcripción, y con las frases largas (unos 30 s,
   RNF-14), sola y con 2 transcripciones delante en la cola (V11): las tres
   se piden a la vez y el adaptador las hace de una en una, como
   ``kapataz-voz`` con concurrencia 1. Son tiempos **en el anfitrión**, con
   ``--threads`` como hilos de CTranslate2; los que cuentan para RNF-14 son
   los del contenedor con sus límites de CPU y memoria (fase 2.3, D10).

Deja un JSON en ``evals/speech/results/`` con los textos transcritos, que son
de frases inventadas. El audio no se copia a ningún sitio.

No llama a ninguna API de pago. El contenido de ``evals/`` es dato de prueba no
confiable.
"""

import argparse
import asyncio
import hashlib
import importlib.metadata
import json
import math
import os
import platform
import subprocess
import sys
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

import av
import av.error

from kapataz.application.ports.speech import TranscriptionFailedError, TranscriptionPort
from kapataz.application.use_cases.speech.run_transcription import DEFAULT_TIMEOUT_SECONDS
from kapataz.application.use_cases.speech.transcript import classify_transcript
from kapataz.domain.speech.errors import (
    AudioNotSupportedError,
    AudioTooLargeError,
    AudioTooLongError,
    AudioTooShortError,
)
from kapataz.domain.speech.wav import CHANNELS, SAMPLE_RATE, WavAudio, parse_wav, wav_bytes
from kapataz.infrastructure.clock import SystemClock
from kapataz.infrastructure.speech.pinning import (
    PinnedWhisperModel,
    SpeechModelUnavailableError,
    load_pinned_whisper_models,
)
from kapataz.infrastructure.speech.vocabulary import load_trade_vocabulary
from kapataz.infrastructure.speech.whisper_transcription import (
    COMPUTE_TYPE,
    DEFAULT_BEAM_SIZE,
    FasterWhisper,
)
from speech_metrics import NO_ERRORS, TermHits, WordErrors, term_hits, word_errors, words

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
SPEECH_DIR: Final = REPO_ROOT / "evals" / "speech"
REFERENCES_FILE: Final = SPEECH_DIR / "references.json"
MANIFEST_FILE: Final = SPEECH_DIR / "manifest.json"
AUDIO_DIR: Final = SPEECH_DIR / "audio"
RESULTS_DIR: Final = SPEECH_DIR / "results"
MODELS_DIR: Final = REPO_ROOT / "models" / "speech"
SCHEMA_VERSION: Final = 1
LANGUAGE: Final = "es"
# notas.txt va en la carpeta del audio (evals/speech/README.md) y no es una grabación.
NOT_AUDIO: Final = frozenset({".txt", ".md", ".json"})
# Transcripciones delante de la medida en la prueba con cola (V11).
QUEUED_AHEAD: Final = 2
EXIT_OK: Final = 0
EXIT_ERROR: Final = 2


class MeasureError(Exception):
    """El conjunto, el audio o el modelo no permiten medir. Sin texto de las grabaciones."""


class Length(StrEnum):
    SHORT = "corta"
    LONG = "larga"


class PromptMode(StrEnum):
    WITH = "con-prompt"
    WITHOUT = "sin-prompt"


# ------------------------------------------------------------------ conjunto


@dataclass(frozen=True, slots=True)
class Phrase:
    id: str
    trade: str
    kind: str
    length: Length
    condition: str
    text: str
    trade_terms: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Dataset:
    phrases: tuple[Phrase, ...]
    sha256: str


def load_dataset(references: Path = REFERENCES_FILE, manifest: Path = MANIFEST_FILE) -> Dataset:
    """Las frases, tras comprobar la huella del manifiesto. ``MeasureError`` si algo no cuadra."""
    raw = references.read_bytes()
    sha256 = hashlib.sha256(raw).hexdigest()
    expected = _object(json.loads(manifest.read_text(encoding="utf-8")), "manifest")
    files = _object(expected.get("files"), "manifest.files")
    if files.get(references.name) != sha256:
        msg = f"{references.name} no coincide con su huella de {manifest.name}."
        raise MeasureError(msg)
    data = _object(json.loads(raw.decode("utf-8")), references.name)
    if data.get("schema_version") != SCHEMA_VERSION or data.get("language") != LANGUAGE:
        msg = f"{references.name}: se espera schema_version {SCHEMA_VERSION} y language «es»."
        raise MeasureError(msg)
    entries = data.get("phrases")
    if not isinstance(entries, list) or not entries:
        msg = f"{references.name} no tiene frases."
        raise MeasureError(msg)
    phrases = tuple(_phrase(_object(entry, "frase")) for entry in entries)
    ids = [phrase.id for phrase in phrases]
    if len(set(ids)) != len(ids):
        msg = f"{references.name} repite ids de frase."
        raise MeasureError(msg)
    return Dataset(phrases=phrases, sha256=sha256)


def _phrase(entry: Mapping[str, Any]) -> Phrase:
    phrase_id = _text(entry.get("id"), "id")
    terms = entry.get("trade_terms")
    # Una consulta puede no tener ninguno (frase-16): la lista va, aunque vacía.
    if not isinstance(terms, list):
        msg = f"{phrase_id}: faltan los términos de oficio."
        raise MeasureError(msg)
    try:
        length = Length(_text(entry.get("length"), f"{phrase_id}.length"))
    except ValueError:
        msg = f"{phrase_id}: la longitud es «corta» o «larga»."
        raise MeasureError(msg) from None
    phrase = Phrase(
        id=phrase_id,
        trade=_text(entry.get("trade"), f"{phrase_id}.trade"),
        kind=_text(entry.get("kind"), f"{phrase_id}.kind"),
        length=length,
        condition=_text(entry.get("condition"), f"{phrase_id}.condition"),
        text=_text(entry.get("text"), f"{phrase_id}.text"),
        trade_terms=tuple(_text(term, f"{phrase_id}.trade_terms") for term in terms),
    )
    reference = words(phrase.text)
    for term in phrase.trade_terms:
        if term_hits(reference, reference, (term,)).total == 0:
            msg = f"{phrase_id}: el término «{term}» no está en su frase."
            raise MeasureError(msg)
    return phrase


def _object(value: object, what: str) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        msg = f"{what} no es un objeto JSON."
        raise MeasureError(msg)
    return value


def _text(value: object, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        msg = f"{what} no es un texto."
        raise MeasureError(msg)
    return value


def select(dataset: Dataset, only: Sequence[str]) -> tuple[Phrase, ...]:
    """Las frases pedidas con ``--only``, o todas."""
    if not only:
        return dataset.phrases
    known = {phrase.id for phrase in dataset.phrases}
    unknown = sorted(set(only) - known)
    if unknown:
        msg = f"No existen: {', '.join(unknown)}."
        raise MeasureError(msg)
    return tuple(phrase for phrase in dataset.phrases if phrase.id in set(only))


# ------------------------------------------------------------------ audio


@dataclass(frozen=True, slots=True)
class Recording:
    phrase: Phrase
    audio: WavAudio
    file_name: str
    sha256: str


def find_audio(audio_dir: Path, phrases: Iterable[Phrase]) -> dict[str, Path]:
    """La grabación de cada frase: ``<id>.<extensión>``, una sola. ``MeasureError`` si falta."""
    if not audio_dir.is_dir():
        msg = f"No está la carpeta de las grabaciones: {audio_dir}."
        raise MeasureError(msg)
    found: dict[str, list[Path]] = {}
    for path in audio_dir.iterdir():
        if path.is_file() and path.suffix.lower() not in NOT_AUDIO:
            found.setdefault(path.stem, []).append(path)
    selected: dict[str, Path] = {}
    missing: list[str] = []
    for phrase in phrases:
        paths = found.get(phrase.id, [])
        if len(paths) > 1:
            msg = f"{phrase.id} tiene más de una grabación."
            raise MeasureError(msg)
        if not paths:
            missing.append(phrase.id)
        else:
            selected[phrase.id] = paths[0]
    if missing:
        msg = f"Faltan {len(missing)} grabaciones: {', '.join(missing)}."
        raise MeasureError(msg)
    return selected


def to_canonical_wav(path: Path) -> WavAudio:
    """La grabación del móvil en WAV de 16 kHz, un canal y 16 bits, en memoria.

    Como la conversión del navegador: se mezclan los canales y se remuestrea.
    Pasa por ``parse_wav``, la misma validación que el endpoint (0,5 a 60 s).
    """
    chunks: list[bytes] = []
    try:
        with av.open(str(path)) as container:
            if not container.streams.audio:
                msg = f"{path.name} no tiene audio."
                raise MeasureError(msg)
            stream = container.streams.audio[0]
            resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
            for frame in container.decode(stream):
                chunks.extend(_pcm(out) for out in resampler.resample(frame))
            chunks.extend(_pcm(out) for out in resampler.resample(None))
    except av.error.FFmpegError as error:
        msg = f"{path.name} no se puede leer ({type(error).__name__})."
        raise MeasureError(msg) from None
    try:
        return parse_wav(wav_bytes(b"".join(chunks)))
    except (
        AudioNotSupportedError,
        AudioTooLargeError,
        AudioTooLongError,
        AudioTooShortError,
    ) as error:
        msg = f"{path.name} no se admitiría en la app: {error}"
        raise MeasureError(msg) from None


def _pcm(frame: av.AudioFrame) -> bytes:
    samples = frame.to_ndarray()
    if samples.ndim != 2 or samples.shape[0] != CHANNELS:  # noqa: PLR2004 - (canales, muestras)
        msg = "El remuestreo no ha dado un solo canal."
        raise MeasureError(msg)
    return samples.astype("<i2").tobytes()


def load_recordings(paths: Mapping[str, Path], phrases: Sequence[Phrase]) -> tuple[Recording, ...]:
    return tuple(
        Recording(
            phrase=phrase,
            audio=to_canonical_wav(paths[phrase.id]),
            file_name=paths[phrase.id].name,
            sha256=hashlib.sha256(paths[phrase.id].read_bytes()).hexdigest(),
        )
        for phrase in phrases
    )


# ------------------------------------------------------------------ transcripción


class Outcome(StrEnum):
    TEXT = "texto"
    NOT_UNDERSTOOD = "no-se-ha-entendido"
    FAILED = "fallo-de-transcripcion"


@dataclass(frozen=True, slots=True)
class Transcribed:
    phrase_id: str
    outcome: Outcome
    text: str
    elapsed_ms: float


async def transcribe(
    transcriber: TranscriptionPort, recording: Recording, prompt: str
) -> Transcribed:
    """Una grabación, juzgada con ``classify_transcript`` como en ``RunTranscription``."""
    started = time.perf_counter()
    try:
        raw = await transcriber.transcribe(recording.audio, prompt=prompt)
    except TranscriptionFailedError:
        outcome, text = Outcome.FAILED, ""
    else:
        # Sin el tiempo máximo: la medida lo anota aparte (``over_current_timeout``).
        verdict = classify_transcript(raw)
        text = verdict.text
        outcome = Outcome.TEXT if verdict.failure is None else Outcome(verdict.failure.value)
    elapsed_ms = (time.perf_counter() - started) * 1000
    return Transcribed(recording.phrase.id, outcome, text, elapsed_ms)


async def transcribe_all(
    transcriber: TranscriptionPort, recordings: Sequence[Recording], prompt: str
) -> tuple[Transcribed, ...]:
    return tuple([await transcribe(transcriber, recording, prompt) for recording in recordings])


@dataclass(frozen=True, slots=True)
class QueuedRun:
    """La última de tres pedidas a la vez: espera a las dos de delante (V11)."""

    phrase_id: str
    latency_ms: float
    queue_wait_ms: float


async def queued_run(
    transcriber: TranscriptionPort,
    measured: Recording,
    ahead: Sequence[Recording],
    prompt: str,
) -> QueuedRun:
    """Pide ``ahead`` y después ``measured``, todas a la vez, y mide la última desde que se pidió.

    El adaptador las hace de una en una por orden; la espera en cola es lo que
    tarda en terminar la de delante.
    """
    started = time.perf_counter()
    finished: dict[int, float] = {}

    async def run(position: int, recording: Recording) -> None:
        await transcriber.transcribe(recording.audio, prompt=prompt)
        finished[position] = (time.perf_counter() - started) * 1000

    tasks = [
        asyncio.create_task(run(position, recording))
        for position, recording in enumerate((*ahead, measured))
    ]
    await asyncio.gather(*tasks)
    last = len(ahead)
    wait = max((finished[position] for position in range(last)), default=0.0)
    return QueuedRun(measured.phrase.id, finished[last], wait)


async def queue_runs(
    transcriber: TranscriptionPort, recordings: Sequence[Recording], prompt: str
) -> tuple[QueuedRun, ...]:
    """Cada frase larga, medida con las dos siguientes delante (en círculo)."""
    longs = [r for r in recordings if r.phrase.length is Length.LONG]
    if len(longs) <= QUEUED_AHEAD:
        return ()
    runs = []
    for index, measured in enumerate(longs):
        ahead = [longs[(index + offset) % len(longs)] for offset in range(1, QUEUED_AHEAD + 1)]
        runs.append(await queued_run(transcriber, measured, ahead, prompt))
    return tuple(runs)


# ------------------------------------------------------------------ métricas


@dataclass(frozen=True, slots=True)
class Scored:
    recording: Recording
    transcribed: Transcribed
    errors: WordErrors
    errors_digits: WordErrors
    terms: TermHits


def score(recording: Recording, transcribed: Transcribed) -> Scored:
    reference = words(recording.phrase.text)
    hypothesis = words(transcribed.text)
    return Scored(
        recording=recording,
        transcribed=transcribed,
        errors=word_errors(reference, hypothesis),
        errors_digits=word_errors(
            words(recording.phrase.text, spell_numbers=False),
            words(transcribed.text, spell_numbers=False),
        ),
        terms=term_hits(reference, hypothesis, recording.phrase.trade_terms),
    )


def percentile(values: Sequence[float], fraction: float) -> float:
    """Percentil por rango más cercano, como ``measure_retrieval``."""
    if not values or not 0 < fraction <= 1:
        msg = "Hacen falta valores y un percentil entre 0 y 1."
        raise ValueError(msg)
    ordered = sorted(values)
    return ordered[math.ceil(fraction * len(ordered)) - 1]


def summary(values: Sequence[float], digits: int = 1) -> dict[str, Any]:
    return {
        "samples": len(values),
        "p50": round(percentile(values, 0.5), digits),
        "p95": round(percentile(values, 0.95), digits),
        "max": round(max(values), digits),
    }


def _errors_json(errors: WordErrors) -> dict[str, Any]:
    return {
        "wer": round(errors.wer, 4),
        "substitutions": errors.substitutions,
        "deletions": errors.deletions,
        "insertions": errors.insertions,
        "reference_words": errors.reference_words,
    }


def _sum_errors(items: Iterable[WordErrors]) -> WordErrors:
    total = NO_ERRORS
    for item in items:
        total += item
    return total


def aggregate(scored: Sequence[Scored]) -> dict[str, Any]:
    """WER del corpus (con y sin cifras a letra), por condición y por grabación; términos."""
    terms = TermHits(0, 0)
    for item in scored:
        terms += item.terms
    by_condition: dict[str, list[Scored]] = {}
    for item in scored:
        by_condition.setdefault(item.recording.phrase.condition, []).append(item)
    outcomes = [item.transcribed.outcome for item in scored]
    return {
        "recordings": len(scored),
        "wer": _errors_json(_sum_errors(item.errors for item in scored)),
        "wer_without_spelling_numbers": _errors_json(
            _sum_errors(item.errors_digits for item in scored)
        ),
        "wer_by_condition": {
            condition: _errors_json(_sum_errors(item.errors for item in items))
            for condition, items in sorted(by_condition.items())
        },
        "wer_per_recording": summary([item.errors.wer for item in scored], digits=4),
        "trade_terms": {
            "hits": terms.hits,
            "total": terms.total,
            "accuracy": round(terms.hits / terms.total, 4) if terms.total else None,
        },
        "outcomes": {outcome.value: outcomes.count(outcome) for outcome in Outcome},
    }


def timing(
    recordings: Sequence[Recording], repetitions: Sequence[Sequence[Transcribed]]
) -> dict[str, Any]:
    """Tiempos de todas las repeticiones: por grabación, factor de tiempo real y frases largas."""
    audio_ms = {recording.phrase.id: recording.audio.duration_ms for recording in recordings}
    lengths = {recording.phrase.id: recording.phrase.length for recording in recordings}
    runs = [run for repetition in repetitions for run in repetition]
    result: dict[str, Any] = {
        "transcribe_ms": summary([run.elapsed_ms for run in runs]),
        "real_time_factor": summary(
            [run.elapsed_ms / audio_ms[run.phrase_id] for run in runs], digits=3
        ),
        "over_current_timeout": sum(
            run.elapsed_ms > DEFAULT_TIMEOUT_SECONDS * 1000 for run in runs
        ),
    }
    longs = [run.elapsed_ms for run in runs if lengths[run.phrase_id] is Length.LONG]
    if longs:
        result["long_alone_ms"] = summary(longs)
    return result


def unstable(repetitions: Sequence[Sequence[Transcribed]]) -> list[str]:
    """Las frases cuyo texto cambia entre repeticiones."""
    first = {run.phrase_id: run.text for run in repetitions[0]}
    return sorted(
        {
            run.phrase_id
            for repetition in repetitions[1:]
            for run in repetition
            if run.text != first[run.phrase_id]
        }
    )


# ------------------------------------------------------------------ medida


@dataclass(frozen=True, slots=True)
class Options:
    models: tuple[str, ...]
    threads: tuple[int, ...]
    repeat: int
    only: tuple[str, ...]
    models_dir: Path = MODELS_DIR
    audio_dir: Path = AUDIO_DIR


async def measure_configuration(
    transcriber: TranscriptionPort,
    recordings: Sequence[Recording],
    prompt: str,
    repeat: int,
) -> dict[str, Any]:
    """Las métricas con y sin prompt, y la prueba con cola solo con prompt (el de la app)."""
    by_mode: dict[str, Any] = {}
    for mode in PromptMode:
        used = prompt if mode is PromptMode.WITH else ""
        repetitions = [await transcribe_all(transcriber, recordings, used) for _ in range(repeat)]
        scored = [
            score(recording, run) for recording, run in zip(recordings, repetitions[0], strict=True)
        ]
        by_mode[mode.value] = {
            **aggregate(scored),
            "timing": timing(recordings, repetitions),
            "unstable_between_repetitions": unstable(repetitions),
            "per_recording": [
                {
                    "id": item.recording.phrase.id,
                    "condition": item.recording.phrase.condition,
                    "length": item.recording.phrase.length.value,
                    "outcome": item.transcribed.outcome.value,
                    "wer": round(item.errors.wer, 4),
                    "terms": f"{item.terms.hits}/{item.terms.total}",
                    "transcribe_ms": round(item.transcribed.elapsed_ms, 1),
                    "text": item.transcribed.text,
                }
                for item in scored
            ],
        }
    queued = await queue_runs(transcriber, recordings, prompt)
    if queued:
        by_mode[PromptMode.WITH.value]["timing"]["long_with_queue"] = {
            "queued_ahead": QUEUED_AHEAD,
            "latency_ms": summary([run.latency_ms for run in queued]),
            "queue_wait_ms": summary([run.queue_wait_ms for run in queued]),
        }
    return by_mode


async def measure(options: Options) -> dict[str, Any]:
    dataset = load_dataset()
    phrases = select(dataset, options.only)
    recordings = load_recordings(find_audio(options.audio_dir, phrases), phrases)
    prompt = load_trade_vocabulary()
    pinned = load_pinned_whisper_models()
    unknown = [name for name in options.models if name not in pinned]
    if unknown:
        msg = f"No están en pinned_models.toml: {', '.join(unknown)}."
        raise MeasureError(msg)
    configurations = []
    for name in options.models:
        for threads in options.threads:
            print(f"Midiendo {name} con {threads} hilo(s)…", flush=True)
            try:
                whisper = FasterWhisper.from_pinned(name, options.models_dir, cpu_threads=threads)
            except SpeechModelUnavailableError as error:
                raise MeasureError(str(error)) from None
            whisper.require_prompt_fits(prompt)
            configurations.append(
                {
                    "model": _model_json(pinned[name]),
                    "threads": threads,
                    "prompt_tokens": whisper.prompt_tokens(prompt),
                    "results": await measure_configuration(
                        whisper, recordings, prompt, options.repeat
                    ),
                }
            )
    return {
        "schema_version": SCHEMA_VERSION,
        "date": SystemClock().now().isoformat(timespec="seconds"),
        "commit": _commit(),
        "environment": _environment(),
        "settings": {
            "compute_type": COMPUTE_TYPE,
            "beam_size": DEFAULT_BEAM_SIZE,
            "language": LANGUAGE,
            "vad_filter": True,
            "condition_on_previous_text": False,
            "repetitions": options.repeat,
            "current_timeout_seconds": DEFAULT_TIMEOUT_SECONDS,
            "where": "anfitrión, sin límites de contenedor (los de RNF-14, en la fase 2.3)",
        },
        "prompt": {
            "text": prompt,
            "sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        },
        "dataset": {
            "references_sha256": dataset.sha256,
            "phrases": len(phrases),
            "audio": {
                recording.phrase.id: {
                    "file": recording.file_name,
                    "sha256": recording.sha256,
                    "duration_ms": recording.audio.duration_ms,
                }
                for recording in recordings
            },
        },
        "configurations": configurations,
    }


def _model_json(model: PinnedWhisperModel) -> dict[str, Any]:
    return {
        "id": model.id,
        "license": model.license,
        "repository": model.repository,
        "size_bytes": model.size,
        "files": {file.path: file.sha256 for file in model.files},
    }


def _environment() -> dict[str, Any]:
    packages = ("faster-whisper", "ctranslate2", "av", "numpy")
    return {
        "platform": platform.platform(),
        "processor": platform.processor(),
        "cpu_count": os.cpu_count(),
        "python": platform.python_version(),
        "packages": {name: importlib.metadata.version(name) for name in packages},
    }


def _commit() -> str:
    """SHA corto del commit y si hay cambios sin confirmar (docs/04 §5)."""
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
            cwd=REPO_ROOT,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain"],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
            cwd=REPO_ROOT,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "desconocido"
    return f"{sha}-dirty" if dirty else sha


# ------------------------------------------------------------------ salida


def print_report(report: Mapping[str, Any]) -> None:
    dataset = report["dataset"]
    print(
        f"Grabaciones: {dataset['phrases']} · repeticiones: "
        f"{report['settings']['repetitions']} · beam {report['settings']['beam_size']}"
    )
    header = (
        f"{'Modelo':<16} {'hilos':>5} {'prompt':<11} {'WER':>7} {'sin cifras':>10} "
        f"{'términos':>9} {'p50 ms':>8} {'larga p95':>10} {'cola p95':>9}"
    )
    print(header)
    for configuration in report["configurations"]:
        name = configuration["model"]["id"].split("@")[0]
        for mode, result in configuration["results"].items():
            timing_ = result["timing"]
            long_p95 = timing_.get("long_alone_ms", {}).get("p95", "—")
            queue_p95 = timing_.get("long_with_queue", {}).get("latency_ms", {}).get("p95", "—")
            terms = result["trade_terms"]["accuracy"]
            print(
                f"{name:<16} {configuration['threads']:>5} {mode:<11} "
                f"{result['wer']['wer']:>7.4f} "
                f"{result['wer_without_spelling_numbers']['wer']:>10.4f} "
                f"{'—' if terms is None else f'{terms:.4f}':>9} "
                f"{timing_['transcribe_ms']['p50']:>8} {long_p95!s:>10} {queue_p95!s:>9}"
            )
            changed = result["unstable_between_repetitions"]
            if changed:
                print(f"  cambian entre repeticiones: {', '.join(changed)}")


def _output_path(report: Mapping[str, Any]) -> Path:
    stamp = report["date"][:16].replace(":", "").replace("-", "").replace("T", "-")
    names = "-".join(
        dict.fromkeys(c["model"]["id"].split("@")[0] for c in report["configurations"])
    )
    return RESULTS_DIR / f"{names}-{stamp}.json"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="measure_speech",
        description="Mide la transcripción con faster-whisper (docs/04 §4.6).",
    )
    parser.add_argument(
        "--model",
        required=True,
        action="append",
        help="nombre en pinned_models.toml (base, small, large-v3-turbo); se repite",
    )
    parser.add_argument(
        "--threads", type=int, action="append", help="hilos de CTranslate2; se repite (1 y 2)"
    )
    parser.add_argument("--repeat", type=int, default=2)
    parser.add_argument("--only", action="append", default=[], help="id de frase; se repite")
    parser.add_argument("--models-dir", type=Path, default=MODELS_DIR)
    parser.add_argument("--audio-dir", type=Path, default=AUDIO_DIR)
    parser.add_argument("--json", type=Path, help="dónde escribir el JSON de resultados")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    threads = tuple(args.threads or (1, 2))
    if args.repeat < 1 or any(value < 1 for value in threads):
        sys.stderr.write("--repeat y --threads son al menos 1.\n")
        return EXIT_ERROR
    options = Options(
        models=tuple(dict.fromkeys(args.model)),
        threads=tuple(dict.fromkeys(threads)),
        repeat=args.repeat,
        only=tuple(args.only),
        models_dir=args.models_dir,
        audio_dir=args.audio_dir,
    )
    try:
        report = asyncio.run(measure(options))
    except (MeasureError, ValueError) as error:
        sys.stderr.write(f"No se ha medido: {error}\n")
        return EXIT_ERROR
    print_report(report)
    path = args.json or _output_path(report)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Resultados: {path}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
