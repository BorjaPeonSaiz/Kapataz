# /// script
# requires-python = "==3.12.*"
# dependencies = ["qwen-tts==0.1.1", "torch==2.8.0", "torchaudio==2.8.0"]
# [[tool.uv.index]]
# name = "cu128"
# url = "https://download.pytorch.org/whl/cu128"
# explicit = true
# [tool.uv.sources]
# torch = { index = "cu128" }
# torchaudio = { index = "cu128" }
# ///
"""Genera un WAV por cada frase de narration.json y social.json: uv run --script speak.py SALIDA

Usa Qwen3-TTS (Apache 2.0) en la tarjeta gráfica del equipo: el texto no sale de él. Las voces de
voices/ son inventadas, creadas a partir de una descripción; no imitan a nadie. Las dependencias
viven en un entorno aparte de uv y no son del proyecto.

Solo genera las frases que han cambiado de texto o de voz desde la última vez.
"""

import hashlib
import json
import sys
from pathlib import Path

import librosa
import numpy as np
import soundfile

HERE = Path(__file__).parent
MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"
REVISION = "fd4b254389122332181a7c3db7f27e918eec64e3"
BATCH = 6
# Segundos por letra que puede durar una frase bien dicha. Fuera de ahí, el modelo se ha comido algo
# o ha añadido algo, y se repite.
PACE = (0.045, 0.115)
TRIES = 4
SILENCE = 0.01


def load_lines() -> dict[str, tuple[str, str]]:
    """De cada frase, su voz y lo que dice. «say» es cómo se pronuncia, si no es como se escribe."""
    lines = {}
    for name in ("narration.json", "social.json"):
        for key, line in json.loads((HERE / name).read_text(encoding="utf-8")).items():
            lines[key] = (line.get("voice", "narrador"), line.get("say", line["text"]))
    return lines


def fingerprint(voice: str, text: str) -> str:
    reference = (HERE / "voices" / f"{voice}.flac").read_bytes()
    return hashlib.sha256(reference + f"{REVISION}|{text}".encode()).hexdigest()


def clean(samples: np.ndarray) -> np.ndarray:
    """Sin silencios en los extremos y todas al mismo volumen."""
    trimmed, _ = librosa.effects.trim(samples, top_db=38, frame_length=1024, hop_length=256)
    spoken = trimmed[np.abs(trimmed) > SILENCE]
    gain = min(0.1 / np.sqrt(np.mean(spoken**2)), 0.89 / np.abs(trimmed).max())
    return np.pad(trimmed * gain, (600, 2400))


def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    index = out / "index"
    done: dict[str, str] = json.loads(index.read_text()) if index.exists() else {}
    lines = load_lines()
    marks = {key: fingerprint(*line) for key, line in lines.items()}
    pending = [k for k in lines if done.get(k) != marks[k] or not (out / f"{k}.wav").exists()]
    if not pending:
        return

    # Tarda en cargar y avisa de programas que no hacen falta (SoX): solo si hay algo que generar.
    import torch  # noqa: PLC0415
    from qwen_tts import Qwen3TTSModel  # noqa: PLC0415

    model = Qwen3TTSModel.from_pretrained(
        MODEL,
        revision=REVISION,
        device_map="cuda:0",
        dtype=torch.bfloat16,
        attn_implementation="sdpa",
    )
    for voice in sorted({lines[key][0] for key in pending}):
        prompt = model.create_voice_clone_prompt(
            ref_audio=str(HERE / "voices" / f"{voice}.flac"),
            ref_text=(HERE / "voices" / "texto.txt").read_text(encoding="utf-8").strip(),
        )
        # Las de largo parecido, juntas: la tanda dura lo que la más larga.
        queue = sorted((k for k in pending if lines[k][0] == voice), key=lambda k: len(lines[k][1]))
        for attempt in range(TRIES):
            failed = []
            for first in range(0, len(queue), BATCH):
                keys = queue[first : first + BATCH]
                texts = [lines[key][1] for key in keys]
                torch.manual_seed(attempt)
                sounds, rate = model.generate_voice_clone(
                    text=texts,
                    language=["Spanish"] * len(keys),
                    voice_clone_prompt=prompt,
                    max_new_tokens=int(max(map(len, texts)) * PACE[1] * 12.5) + 40,
                )
                for key, text, sound in zip(keys, texts, sounds, strict=True):
                    samples = clean(sound)
                    pace = len(samples) / rate / len(text)
                    print(f"{key}: {len(samples) / rate:.1f} s, {pace:.3f} s/letra", flush=True)  # noqa: T201
                    if not PACE[0] < pace < PACE[1]:
                        failed.append(key)
                        continue
                    soundfile.write(out / f"{key}.wav", samples, rate, subtype="PCM_16")
                    done[key] = marks[key]
                    index.write_text(json.dumps(done))
            queue = failed
            if not queue:
                break
        if queue:
            sys.exit(f"Frases que no han salido bien: {', '.join(queue)}")


if __name__ == "__main__":
    main()
