"""Monta el vídeo vertical para redes con los planos de social.ts (record.sh redes).

Escribe en `/out` un MP4 de 1080 x 1920, su SRT y la portada. El rótulo de arriba, que dice que los
datos son inventados y la IA simulada, no se quita: la aplicación grabada oculta su propia banda.
"""

import json
import textwrap
from bisect import bisect_right
from dataclasses import dataclass, field
from fractions import Fraction
from functools import cache
from pathlib import Path

import av
import numpy as np
from assemble import (
    FRAMES,
    HERE,
    OUT,
    RATE,
    WEB,
    Caption,
    SoundTrack,
    font,
    voice,
    write_captions,
)
from PIL import Image, ImageDraw, ImageFilter

WIDTH, HEIGHT, FPS = 1080, 1920, 30
BRAND, DEEP, CREAM, INK = "#b04e24", "#8f3e1c", "#fff7ed", "#3a2e28"
NOTICE = "Demo con datos inventados e IA simulada"
SCREEN = (780, 1240)  # El móvil, píxel a píxel como se grabó.
LEFT, TOP, PEEK = (WIDTH - SCREEN[0]) // 2, 500, 1180
BEZEL, RADIUS = 16, 54
LINE = 27  # Letras por línea de subtítulo.
RISE = 0.55  # Lo que tarda el móvil en subir tras el gancho.
SHOTS = ("2", "2b", "3", "4", "5", "6", "6b", "7", "7b")


@dataclass
class Timeline:
    seconds: float = 0.0
    sounds: list[tuple[float, np.ndarray]] = field(default_factory=list)
    captions: list[Caption] = field(default_factory=list)

    def say(self, line: str, said: dict[str, str], start: float) -> float:
        samples = voice(line)
        length = len(samples) / RATE
        self.sounds.append((start, samples))
        by_user = said.get("voice") == "dictado"
        pieces = split(f"«{said['text']}»" if by_user else said["text"])
        letters = sum(map(len, pieces))
        for piece in pieces:
            share = length * len(piece) / letters
            self.captions.append(Caption(start, start + share, piece, by_user))
            start += share
        return length

    def shown(self, now: float) -> Caption | None:
        """El último que ha empezado: se queda a la vista hasta el siguiente."""
        return next((c for c in reversed(self.captions) if c.start <= now), None)


def split(text: str) -> list[str]:
    """Trozos de tres líneas como mucho, con letra grande y sin dejar una palabra suelta."""
    count = len(textwrap.wrap(text, LINE))
    width = next(w for w in range(1, LINE + 1) if len(textwrap.wrap(text, w)) <= count)
    lines = textwrap.wrap(text, width)
    return ["\n".join(lines[i : i + 3]) for i in range(0, len(lines), 3)]


@cache
def corners() -> Image.Image:
    mask = Image.new("L", SCREEN, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, SCREEN[0] - 1, SCREEN[1] - 1), RADIUS, fill=255)
    return mask


@cache
def backdrop() -> Image.Image:
    shade = Image.linear_gradient("L").resize((WIDTH, HEIGHT))
    image = Image.composite(
        Image.new("RGB", (WIDTH, HEIGHT), DEEP), Image.new("RGB", (WIDTH, HEIGHT), BRAND), shade
    )
    draw = ImageDraw.Draw(image)
    small = font("Inter-SemiBold", 30)
    half = draw.textlength(NOTICE, font=small) / 2 + 28
    middle = WIDTH / 2
    draw.rounded_rectangle((middle - half, 150, middle + half, 208), 29, fill=INK)
    draw.text((middle, 179), NOTICE, font=small, fill=CREAM, anchor="mm")
    return image


@cache
def stand(top: int) -> Image.Image:
    """El fondo con la carcasa del móvil a esa altura."""
    image = backdrop().copy()
    box = (LEFT - BEZEL, top - BEZEL, LEFT + SCREEN[0] + BEZEL, top + SCREEN[1] + BEZEL)
    shadow = Image.new("L", image.size, 0)
    ImageDraw.Draw(shadow).rounded_rectangle(
        (box[0], box[1] + 18, box[2], box[3] + 18), RADIUS + BEZEL, fill=120
    )
    image.paste("#2b1a10", mask=shadow.filter(ImageFilter.GaussianBlur(26)))
    ImageDraw.Draw(image).rounded_rectangle(box, RADIUS + BEZEL, fill="#201813")
    return image


def phone(screen: Path, top: int, caption: Caption | None) -> Image.Image:
    image = stand(top).copy()
    image.paste(Image.open(screen).convert("RGB"), (LEFT, top), corners())
    if caption:
        ImageDraw.Draw(image).multiline_text(
            (WIDTH // 2, 348),
            caption.text,
            font=font("Poppins-Bold", 58),
            fill="#ffd9a8" if caption.spoken_by_user else "#ffffff",
            anchor="mm",
            align="center",
            spacing=14,
        )
    return image


def hook(image: Image.Image) -> Image.Image:
    """La primera imagen: es lo que se ve antes de darle a reproducir, y la portada."""
    ImageDraw.Draw(image).multiline_text(
        (WIDTH // 2, 660),
        "¿Otra noche\nhaciendo\npresupuestos?",
        font=font("Poppins-Bold", 118),
        fill="#ffffff",
        anchor="mm",
        align="center",
        spacing=22,
    )
    return image


def closing() -> Image.Image:
    image = backdrop().copy()
    draw = ImageDraw.Draw(image)
    icon = Image.open(HERE.parent / "public/icons/icon-512.png").convert("RGB").resize((300, 300))
    mask = Image.new("L", icon.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, 299, 299), 62, fill=255)
    image.paste(icon, (WIDTH // 2 - 150, 520), mask)
    for y, text, face, size, color in (
        (930, "Kapataz", "Poppins-Bold", 130, "#ffffff"),
        (1080, "Menos papeleo", "Poppins-Bold", 62, "#ffd9a8"),
        (1160, "al acabar el día", "Poppins-Bold", 62, "#ffd9a8"),
        (1330, "Presupuestos y facturas para autónomos", "Inter-SemiBold", 38, CREAM),
        (1390, "Un proyecto en desarrollo de KodigoLab", "Inter-SemiBold", 38, CREAM),
    ):
        draw.text((WIDTH // 2, y), text, font=font(face, size), fill=color, anchor="mm")
    return image


type Moment = tuple[float, Path | None, int]


def plan() -> tuple[Timeline, list[Moment], float]:
    """Cada imagen distinta con el instante en que aparece: el móvil a su altura, o el cierre."""
    script = json.loads((HERE / "narration.json").read_text(encoding="utf-8"))
    script |= json.loads((HERE / "social.json").read_text(encoding="utf-8"))
    timeline = Timeline()
    first = FRAMES / SHOTS[0] / "0.jpg"
    rise = timeline.say("s1", script["s1"], 0.25) + 0.45
    moments: list[Moment] = [(0.0, first, PEEK)]
    steps = round(RISE * FPS)
    for step in range(1, steps + 1):
        eased = 1 - (1 - step / steps) ** 3
        moments.append((rise + step / FPS, first, round(PEEK + (TOP - PEEK) * eased)))
    timeline.seconds = rise + RISE

    for shot in SHOTS:
        folder = FRAMES / shot
        take = json.loads((folder / "take.json").read_text())
        begin, start = take["frames"][0], timeline.seconds
        for index, stamp in enumerate(take["frames"]):
            moments.append((start + (stamp - begin) / 1000, folder / f"{index}.jpg", TOP))
        for line in take["speech"]:
            at = start + max(0.0, (line["start"] - begin) / 1000)
            timeline.say(line["id"], script[line["id"]], at)
        timeline.seconds = start + (take["end"] - begin) / 1000

    ending = timeline.seconds
    moments.append((ending, None, TOP))
    timeline.seconds += 0.3 + timeline.say("s8", script["s8"], ending + 0.3) + 1.6
    return timeline, moments, rise


def mix(timeline: Timeline, seconds: float) -> np.ndarray:
    sound = np.zeros(round(seconds * RATE), dtype=np.float32)
    for start, samples in timeline.sounds:
        at = round(start * RATE)
        sound[at : at + len(samples)] += samples[: len(sound) - at]
    return sound


def main() -> None:
    timeline, moments, rise = plan()
    starts = [moment[0] for moment in moments]
    total = round(timeline.seconds * FPS)
    OUT.mkdir(exist_ok=True)
    path = OUT / "kapataz-redes.mp4"
    with av.open(str(path), "w", options=WEB) as target:
        video = target.add_stream("libx264", rate=FPS)
        encoder = video.codec_context
        encoder.width, encoder.height, encoder.pix_fmt = WIDTH, HEIGHT, "yuv420p"
        encoder.options = {"crf": "18", "preset": "veryfast"}
        audio = target.add_stream("aac", rate=RATE, layout="mono")
        track = SoundTrack(target, audio, mix(timeline, total / FPS))
        shown = None
        for index in range(total):
            now = index / FPS
            moment = moments[bisect_right(starts, now) - 1]
            # El gancho ya se lee en el cartel.
            caption = timeline.shown(now) if now >= rise + RISE else None
            if caption and caption.text == timeline.captions[0].text:
                caption = None
            if shown != (moment, caption):
                shown = (moment, caption)
                _, screen, top = moment
                image = closing() if screen is None else phone(screen, top, caption)
                if now < rise:
                    image = hook(image)
                    if index == 0:
                        image.save(OUT / "kapataz-redes-portada.jpg", quality=92)
                frame = av.VideoFrame.from_image(image).reformat(format="yuv420p")
            frame.pts, frame.time_base = index, Fraction(1, FPS)
            target.mux(video.encode(frame))
            track.write(now)
        target.mux(video.encode(None))
        track.close()
    write_captions(path.with_suffix(".srt"), timeline.captions, 0)
    print(f"{path.name}: {timeline.seconds:.0f} s")  # noqa: T201


if __name__ == "__main__":
    main()
