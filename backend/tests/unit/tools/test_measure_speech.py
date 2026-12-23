"""La herramienta de evaluación de la voz sin Whisper ni grabaciones reales (docs/04 §4.6).

El audio de las pruebas es un tono generado con PyAV; la transcripción, un
doble del puerto. La medida real necesita las grabaciones de Borja y los
modelos en local.
"""

import asyncio
import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
import pytest

import measure_speech
from kapataz.application.ports.speech import TranscriptionFailedError
from kapataz.domain.speech.wav import WavAudio, parse_wav, wav_bytes
from measure_speech import (
    EXIT_ERROR,
    Length,
    MeasureError,
    Outcome,
    Phrase,
    PromptMode,
    Recording,
    find_audio,
    load_dataset,
    measure_configuration,
    queue_runs,
    select,
    to_canonical_wav,
    transcribe,
    transcribe_all,
    unstable,
)

pytestmark = pytest.mark.req("RF-VO-02")

PROMPT = "Vocabulario: diferencial, rozas."


def _phrase(phrase_id: str, text: str, terms: tuple[str, ...], length=Length.SHORT) -> Phrase:
    return Phrase(
        id=phrase_id,
        trade="electricista",
        kind="presupuesto",
        length=length,
        condition="silencio",
        text=text,
        trade_terms=terms,
    )


def _recording(phrase: Phrase, duration_ms: int) -> Recording:
    samples = duration_ms * 16
    audio = parse_wav(wav_bytes(b"\x00\x00" * samples))
    return Recording(phrase=phrase, audio=audio, file_name=f"{phrase.id}.m4a", sha256="0" * 64)


class _Transcriber:
    """Devuelve el texto de cada grabación según su duración; anota los prompts."""

    def __init__(self, texts: dict[int, str], *, delay: float = 0.0) -> None:
        self.texts = texts
        self.delay = delay
        self.prompts: list[str] = []
        self._lock = asyncio.Lock()

    async def transcribe(self, audio: WavAudio, *, prompt: str) -> str:
        # De una en una, como el hilo único de FasterWhisper.
        async with self._lock:
            self.prompts.append(prompt)
            await asyncio.sleep(self.delay)
            text = self.texts[audio.duration_ms]
        if text == "fallo":
            msg = "fallo"
            raise TranscriptionFailedError(msg)
        return text


# ------------------------------------------------------------------ conjunto


def test_el_conjunto_versionado_cuadra_con_su_manifiesto():
    dataset = load_dataset()

    assert len(dataset.phrases) == 40
    assert sum(phrase.length is Length.LONG for phrase in dataset.phrases) == 4


def _write_dataset(
    tmp_path: Path, phrases: Sequence[Mapping[str, object]], *, sha: str | None = None
) -> tuple[Path, Path]:
    references = tmp_path / "references.json"
    references.write_text(
        json.dumps({"schema_version": 1, "language": "es", "phrases": phrases}), encoding="utf-8"
    )
    digest = sha or hashlib.sha256(references.read_bytes()).hexdigest()
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"files": {"references.json": digest}}), encoding="utf-8")
    return references, manifest


_ENTRY = {
    "id": "frase-01",
    "trade": "electricista",
    "kind": "presupuesto",
    "length": "corta",
    "condition": "silencio",
    "text": "Abrir rozas en el pasillo.",
    "trade_terms": ["rozas"],
}


def test_unas_referencias_cambiadas_no_se_miden(tmp_path):
    references, manifest = _write_dataset(tmp_path, [_ENTRY], sha="0" * 64)

    with pytest.raises(MeasureError, match="huella"):
        load_dataset(references, manifest)


def test_un_termino_que_no_esta_en_su_frase_no_se_mide(tmp_path):
    references, manifest = _write_dataset(tmp_path, [{**_ENTRY, "trade_terms": ["solera"]}])

    with pytest.raises(MeasureError, match="solera"):
        load_dataset(references, manifest)


def test_ids_repetidos_no_se_miden(tmp_path):
    references, manifest = _write_dataset(tmp_path, [_ENTRY, _ENTRY])

    with pytest.raises(MeasureError, match="repite"):
        load_dataset(references, manifest)


def test_only_elige_frases_y_rechaza_las_que_no_existen(tmp_path):
    references, manifest = _write_dataset(tmp_path, [_ENTRY, {**_ENTRY, "id": "frase-02"}])
    dataset = load_dataset(references, manifest)

    assert [p.id for p in select(dataset, ["frase-02"])] == ["frase-02"]
    assert len(select(dataset, [])) == 2
    with pytest.raises(MeasureError, match="frase-09"):
        select(dataset, ["frase-09"])


# ------------------------------------------------------------------ audio


def _tone(path: Path, *, codec: str, rate: int, seconds: float) -> None:
    """Un tono estéreo de 440 Hz, como una grabación del móvil."""
    with av.open(str(path), "w") as container:
        stream = container.add_stream(codec, rate=rate, layout="stereo")
        assert isinstance(stream, av.AudioStream)
        frame_size = stream.codec_context.frame_size or 1024
        total = int(rate * seconds)
        time = np.arange(total) / rate
        wave = (np.sin(2 * math.pi * 440 * time) * 0.3).astype(np.float32)
        planes = np.stack([wave, wave])
        audio_format = "fltp" if codec == "aac" else "s16"
        for start in range(0, total, frame_size):
            chunk = planes[:, start : start + frame_size]
            if audio_format == "s16":
                chunk = (chunk * 32767).astype("<i2").T.reshape(1, -1)
                frame = av.AudioFrame.from_ndarray(chunk, format="s16", layout="stereo")
            else:
                frame = av.AudioFrame.from_ndarray(chunk, format="fltp", layout="stereo")
            frame.sample_rate = rate
            frame.pts = start
            frame.time_base = Fraction(1, rate)
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)


@pytest.mark.parametrize(
    ("name", "codec", "rate"), [("m4a", "aac", 44_100), ("wav", "pcm_s16le", 48_000)]
)
def test_la_grabacion_del_movil_pasa_a_wav_canonico(tmp_path, name, codec, rate):
    path = tmp_path / f"frase-01.{name}"
    _tone(path, codec=codec, rate=rate, seconds=2.0)

    audio = to_canonical_wav(path)

    assert parse_wav(wav_bytes(audio.content[44:])) == audio
    assert 1_900 <= audio.duration_ms <= 2_100
    samples = np.frombuffer(audio.content, dtype="<i2", offset=44)
    assert np.abs(samples).max() > 5_000


def test_una_grabacion_de_menos_de_medio_segundo_no_se_admitiria(tmp_path):
    path = tmp_path / "frase-01.wav"
    _tone(path, codec="pcm_s16le", rate=16_000, seconds=0.2)

    with pytest.raises(MeasureError, match="no se admitiría"):
        to_canonical_wav(path)


def test_un_fichero_que_no_es_audio_no_se_mide(tmp_path):
    path = tmp_path / "frase-01.m4a"
    path.write_bytes(b"esto no es audio" * 10)

    with pytest.raises(MeasureError, match=r"frase-01\.m4a"):
        to_canonical_wav(path)


def test_cada_frase_tiene_una_grabacion_y_las_notas_no_cuentan(tmp_path):
    phrases = [_phrase("frase-01", "rozas", ("rozas",)), _phrase("frase-02", "rozas", ("rozas",))]
    (tmp_path / "frase-01.m4a").write_bytes(b"x")
    (tmp_path / "notas.txt").write_text("móvil", encoding="utf-8")

    with pytest.raises(MeasureError, match="Faltan 1 grabaciones: frase-02"):
        find_audio(tmp_path, phrases)

    (tmp_path / "frase-02.m4a").write_bytes(b"x")
    assert set(find_audio(tmp_path, phrases)) == {"frase-01", "frase-02"}

    (tmp_path / "frase-02.wav").write_bytes(b"x")
    with pytest.raises(MeasureError, match="más de una"):
        find_audio(tmp_path, phrases)


def test_sin_la_carpeta_de_grabaciones_no_se_mide(tmp_path):
    with pytest.raises(MeasureError, match="carpeta"):
        find_audio(tmp_path / "audio", [])


def test_sin_grabaciones_la_orden_termina_con_error(tmp_path, capsys):
    code = measure_speech.main(["--model", "base", "--audio-dir", str(tmp_path / "audio")])

    assert code == EXIT_ERROR
    assert "No se ha medido" in capsys.readouterr().err


# ------------------------------------------------------------------ medida


def test_vacio_o_alucinacion_es_no_se_ha_entendido_y_un_fallo_no_tiene_texto():
    recordings = [
        _recording(_phrase(f"frase-0{i}", "rozas", ("rozas",)), 1_000 + i) for i in range(1, 4)
    ]
    transcriber = _Transcriber({1_001: "  ", 1_002: "Gracias por ver el vídeo.", 1_003: "fallo"})

    results = [asyncio.run(transcribe(transcriber, r, PROMPT)) for r in recordings]

    assert [r.outcome for r in results] == [
        Outcome.NOT_UNDERSTOOD,
        Outcome.NOT_UNDERSTOOD,
        Outcome.FAILED,
    ]
    assert results[2].text == ""


def test_un_texto_demasiado_largo_cuenta_como_fallo_pero_se_puntua():
    recording = _recording(_phrase("frase-01", "rozas", ("rozas",)), 1_001)
    transcriber = _Transcriber({1_001: " rozas" * 1_000})

    result = asyncio.run(transcribe(transcriber, recording, PROMPT))

    assert result.outcome is Outcome.FAILED
    assert result.text.startswith("rozas")


@pytest.mark.req("RF-VO-04")
def test_mide_con_y_sin_prompt_con_wer_terminos_y_repeticiones():
    short = _phrase("frase-01", "Abrir rozas para el tubo corrugado.", ("rozas", "tubo corrugado"))
    other = _phrase("frase-02", "Tres puntos de luz.", ("puntos de luz",))
    recordings = [_recording(short, 1_000), _recording(other, 2_000)]
    transcriber = _Transcriber(
        {1_000: "Abrir rosas para el tubo corrugado.", 2_000: "3 puntos de luz."}
    )

    results = asyncio.run(measure_configuration(transcriber, recordings, PROMPT, repeat=2))

    assert transcriber.prompts == [PROMPT] * 4 + [""] * 4
    with_prompt = results[PromptMode.WITH.value]
    assert with_prompt["wer"] == {
        "wer": round(1 / 10, 4),
        "substitutions": 1,
        "deletions": 0,
        "insertions": 0,
        "reference_words": 10,
    }
    # Sin pasar las cifras a letra, «3» frente a «tres» es un error más.
    assert with_prompt["wer_without_spelling_numbers"]["substitutions"] == 2
    assert with_prompt["trade_terms"] == {"hits": 2, "total": 3, "accuracy": round(2 / 3, 4)}
    assert with_prompt["outcomes"] == {
        "texto": 2,
        "no-se-ha-entendido": 0,
        "fallo-de-transcripcion": 0,
    }
    assert with_prompt["unstable_between_repetitions"] == []
    assert with_prompt["timing"]["transcribe_ms"]["samples"] == 4
    assert [item["terms"] for item in with_prompt["per_recording"]] == ["1/2", "1/1"]
    assert PromptMode.WITHOUT.value in results


def test_un_texto_que_cambia_entre_repeticiones_se_anota():
    recording = _recording(_phrase("frase-01", "rozas", ("rozas",)), 1_000)
    first = _Transcriber({1_000: "rozas"})
    second = _Transcriber({1_000: "rosas"})

    repetitions = [
        asyncio.run(transcribe_all(transcriber, [recording], PROMPT))
        for transcriber in (first, second)
    ]

    assert unstable(repetitions) == ["frase-01"]
    assert unstable(repetitions[:1] * 2) == []


@pytest.mark.req("RNF-14")
def test_con_cola_la_larga_espera_a_las_dos_de_delante():
    longs = [
        _recording(_phrase(f"frase-3{i}", "rozas", ("rozas",), Length.LONG), 3_000 + i)
        for i in range(7, 10)
    ]
    transcriber = _Transcriber({r.audio.duration_ms: "rozas" for r in longs}, delay=0.02)

    runs = asyncio.run(queue_runs(transcriber, longs, PROMPT))

    assert [run.phrase_id for run in runs] == ["frase-37", "frase-38", "frase-39"]
    for run in runs:
        assert run.queue_wait_ms >= 35
        assert run.latency_ms >= run.queue_wait_ms + 15
    # Cada medida pide la suya detrás de las dos siguientes.
    assert len(transcriber.prompts) == 9


@pytest.mark.req("RNF-14")
def test_sin_tres_largas_no_hay_prueba_con_cola():
    longs = [_recording(_phrase("frase-37", "rozas", ("rozas",), Length.LONG), 3_000)]

    assert asyncio.run(queue_runs(_Transcriber({3_000: "rozas"}), longs, PROMPT)) == ()


def test_los_resultados_van_a_evals_speech_results_con_los_modelos_y_la_hora():
    report = {
        "date": "2026-12-22T18:05:00+01:00",
        "configurations": [
            {"model": {"id": "base@abc"}},
            {"model": {"id": "base@abc"}},
            {"model": {"id": "small@def"}},
        ],
    }

    assert measure_speech._output_path(report) == (
        measure_speech.RESULTS_DIR / "base-small-20261222-1805.json"
    )
