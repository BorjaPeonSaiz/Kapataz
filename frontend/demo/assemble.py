"""Monta el vídeo de la demo con los fotogramas, los tiempos y la voz de cada capítulo.

Lo lanza record.sh dentro de la imagen de la aplicación, que ya trae PyAV (con x264 y AAC), Pillow
y las fuentes. Escribe en `/out` un MP4 y un SRT por capítulo y, si están todos, el vídeo entero.
"""

import json
import os
import textwrap
from bisect import bisect_right
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import kapataz

FRAMES = Path("/video/frames")
VOICE = Path("/video/voice")
OUT = Path("/out")
HERE = Path(__file__).parent
FONTS = Path(kapataz.__file__).parent / "infrastructure" / "pdf" / "fonts"

WIDTH, HEIGHT = 1920, 1080
STAGE = 960  # Lo de abajo es la franja de los subtítulos: no tapan la aplicación.
FPS = 25
RATE = 48_000
CARD_SECONDS = 2.6
LINE = 62  # Letras por línea de subtítulo.
NOTICE = ("Borrador", "IA simulada", "Datos inventados")

INK, PAPER, MUTED, ACCENT = "#14181f", "#ffffff", "#aab4c2", "#f59e0b"


@dataclass(frozen=True)
class Caption:
    start: float
    end: float
    text: str
    spoken_by_user: bool


@dataclass(frozen=True)
class Chapter:
    number: str
    video: Path
    seconds: float
    sound: np.ndarray
    captions: list[Caption]


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONTS / f"{name}.ttf", size)


def voice(line: str) -> np.ndarray:
    resampler = av.AudioResampler(format="flt", layout="mono", rate=RATE)
    with av.open(str(VOICE / f"{line}.wav")) as source:
        frames = [f for frame in source.decode(audio=0) for f in resampler.resample(frame)]
    frames += resampler.resample(None)
    return np.concatenate([frame.to_ndarray().ravel() for frame in frames])


def split(text: str) -> list[str]:
    """Trozos parecidos de dos líneas como mucho: lo que cabe y lo que da tiempo a leer."""
    pieces = -(-len(text) // (2 * LINE))
    width = min(LINE, len(text) // (2 * pieces) + 8)
    lines = textwrap.wrap(text, max(width, 40))
    return ["\n".join(lines[i : i + 2]) for i in range(0, len(lines), 2)]


def strip(caption: Caption | None) -> Image.Image:
    image = Image.new("RGB", (WIDTH, HEIGHT - STAGE), INK)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, WIDTH, 2), fill=ACCENT)
    for i, text in enumerate(NOTICE):
        draw.text(
            (40, 32 + i * 28), text, font=font("Inter-SemiBold", 20), fill=ACCENT, anchor="lm"
        )
    if caption:
        draw.multiline_text(
            (WIDTH // 2, (HEIGHT - STAGE) // 2 + 1),
            caption.text,
            font=font("Inter-SemiBold", 34),
            fill=ACCENT if caption.spoken_by_user else PAPER,
            anchor="mm",
            align="center",
            spacing=10,
        )
    return image


def card(number: str, title: str) -> Image.Image:
    image = Image.new("RGB", (WIDTH, STAGE), INK)
    draw = ImageDraw.Draw(image)
    middle = WIDTH // 2
    draw.text(
        (middle, 370),
        f"Capítulo {number}",
        font=font("Inter-SemiBold", 34),
        fill=ACCENT,
        anchor="mm",
    )
    draw.text((middle, 470), title, font=font("Poppins-Bold", 76), fill=PAPER, anchor="mm")
    draw.text((middle, 580), "Kapataz", font=font("Inter-Regular", 32), fill=MUTED, anchor="mm")
    return image


def stage(path: Path) -> Image.Image:
    """El fotograma, a la altura del escenario; el del móvil queda centrado."""
    shot = Image.open(path).convert("RGB")
    if shot.size == (WIDTH, STAGE):
        return shot
    width = round(shot.width * STAGE / shot.height)
    image = Image.new("RGB", (WIDTH, STAGE), INK)
    image.paste(shot.resize((width, STAGE), Image.Resampling.HAMMING), ((WIDTH - width) // 2, 0))
    return image


def build(number: str) -> Chapter:
    script = json.loads((HERE / "narration.json").read_text(encoding="utf-8"))
    titles = json.loads((HERE / "chapters.json").read_text(encoding="utf-8"))
    folder = FRAMES / number
    take = json.loads((folder / "take.json").read_text())
    begin = take["frames"][0]
    times = [(stamp - begin) / 1000 + CARD_SECONDS for stamp in take["frames"]]
    seconds = (take["end"] - begin) / 1000 + CARD_SECONDS
    total = round(seconds * FPS)

    sound = np.zeros(round(total / FPS * RATE), dtype=np.float32)
    captions: list[Caption] = []
    for line in take["speech"]:
        samples = voice(line["id"])
        start = max(0.0, (line["start"] - begin) / 1000 + CARD_SECONDS)
        first = round(start * RATE)
        room = len(sound) - first
        sound[first : first + len(samples)] += samples[:room]
        said = script[line["id"]]
        by_user = said.get("voice") == "dictado"
        pieces = split(f"«{said['text']}»" if by_user else said["text"])
        letters = sum(map(len, pieces))
        for piece in pieces:
            length = len(samples) / RATE * len(piece) / letters
            captions.append(Caption(start, start + length, piece, by_user))
            start += length

    path = OUT / f"capitulo-{int(number):02d}.mp4"
    with av.open(str(path), "w") as target:
        video = target.add_stream("libx264", rate=FPS)
        encoder = video.codec_context
        encoder.width, encoder.height, encoder.pix_fmt = WIDTH, HEIGHT, "yuv420p"
        encoder.options = {"crf": "19", "preset": "veryfast"}
        audio = target.add_stream("aac", rate=RATE, layout="mono")
        canvas = Image.new("RGB", (WIDTH, HEIGHT))
        shown: tuple[int, Caption | None] | None = None
        for index in range(total):
            now = index / FPS
            picture = -1 if now < CARD_SECONDS else max(0, bisect_right(times, now) - 1)
            caption = next((c for c in captions if c.start <= now < c.end), None)
            if shown != (picture, caption):
                if shown is None or shown[0] != picture:
                    image = (
                        card(number, titles[number])
                        if picture < 0
                        else stage(folder / f"{picture}.jpg")
                    )
                    canvas.paste(image, (0, 0))
                if shown is None or shown[1] != caption:
                    canvas.paste(strip(caption), (0, STAGE))
                shown = (picture, caption)
                frame = av.VideoFrame.from_image(canvas).reformat(format="yuv420p")
            frame.pts, frame.time_base = index, Fraction(1, FPS)
            target.mux(video.encode(frame))
        target.mux(video.encode(None))
        write_sound(target, audio, sound)
    write_captions(path.with_suffix(".srt"), captions, 0)
    return Chapter(number, path, total / FPS, sound, captions)


def write_sound(
    target: av.container.OutputContainer, stream: av.AudioStream, sound: np.ndarray
) -> None:
    for first in range(0, len(sound), 1024):
        frame = av.AudioFrame.from_ndarray(
            sound[None, first : first + 1024], format="fltp", layout="mono"
        )
        frame.sample_rate, frame.pts, frame.time_base = RATE, first, Fraction(1, RATE)
        target.mux(stream.encode(frame))
    target.mux(stream.encode(None))


def write_captions(path: Path, captions: list[Caption], first: int) -> None:
    def clock(seconds: float) -> str:
        ms = round(seconds * 1000)
        return (
            f"{ms // 3_600_000:02d}:{ms // 60_000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
        )

    path.write_text(
        "\n".join(
            f"{first + i}\n{clock(c.start)} --> {clock(c.end)}\n{c.text}\n"
            for i, c in enumerate(captions, 1)
        ),
        encoding="utf-8",
    )


def join(chapters: list[Chapter]) -> None:
    """El vídeo entero: copia la imagen ya codificada y vuelve a codificar solo el sonido."""
    path = OUT / "kapataz-demo-borrador.mp4"
    captions: list[Caption] = []
    with av.open(str(path), "w") as target:
        video = audio = None
        offset = 0.0
        for chapter in chapters:
            with av.open(str(chapter.video)) as source:
                origin = source.streams.video[0]
                if video is None:
                    video = target.add_stream_from_template(origin)
                    audio = target.add_stream("aac", rate=RATE, layout="mono")
                shift = round(offset / origin.time_base)
                for packet in source.demux(origin):
                    if packet.dts is None:
                        continue
                    packet.pts += shift
                    packet.dts += shift
                    packet.stream = video
                    target.mux(packet)
            captions += [
                Caption(c.start + offset, c.end + offset, c.text, c.spoken_by_user)
                for c in chapter.captions
            ]
            offset += chapter.seconds
        write_sound(target, audio, np.concatenate([c.sound for c in chapters]))
    write_captions(path.with_suffix(".srt"), captions, 0)


def main() -> None:
    OUT.mkdir(exist_ok=True)
    numbers = sorted((p.parent.name for p in FRAMES.glob("*/take.json")), key=int)
    # Cada capítulo es independiente; x264 ya usa varios hilos.
    with ProcessPoolExecutor(max_workers=min(3, os.cpu_count() or 1)) as pool:
        chapters = list(pool.map(build, numbers))
    for chapter in chapters:
        print(f"{chapter.video.name}: {chapter.seconds:.0f} s")  # noqa: T201
    if len(chapters) > 1:
        join(chapters)
        print(f"vídeo entero: {sum(c.seconds for c in chapters):.0f} s")  # noqa: T201


if __name__ == "__main__":
    main()
