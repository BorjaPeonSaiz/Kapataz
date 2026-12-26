"""Fotos simuladas de documentos (Bloque 9b, fase 3; ADR-020, «Ajuste del Bloque 9b»).

Una foto de móvil de cada página de un PDF sintético: la hoja, algo girada y en
perspectiva, sobre una mesa, con la luz desigual, a veces una sombra, algo de
desenfoque, el ruido del sensor y la compresión JPEG. Todo sale de
``random.Random`` con una semilla por foto: misma semilla, mismos píxeles en la
misma plataforma (los bytes del JPEG dependen de la versión de libjpeg).

Sirven para probar la ruta de las fotos y para una primera medida del OCR, no
para decidir (D8): las fotos reales de un móvil son las que fijan el umbral.
No se guardan en el repositorio: se regeneran en memoria con su semilla
(``tools/measure_photos.py``), porque cada una pesa megas.

Cada perfil fuerza una causa típica de una foto mala, en dos grados:

- ``buena``: la foto normal, sin nada forzado;
- ``giro``: la hoja torcida y en perspectiva, como hecha de lado;
- ``desenfoque``: el móvil movido o sin enfocar;
- ``sombra``: la sombra del móvil o de la mano sobre parte de la hoja;
- ``poca_luz``: poca luz, con poco contraste y mucho ruido.
"""

import hashlib
import math
import random
from dataclasses import dataclass
from enum import StrEnum
from io import BytesIO

import pypdfium2 as pdfium
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter

# Foto vertical de 12 Mpx, la de un móvil corriente, con la hoja ocupando la
# mayor parte. La página se rasteriza a 300 ppp (2.480 × 3.508 px en A4).
PHOTO_SIZE = (3000, 4000)
PAGE_DPI = 300
_POINTS_PER_INCH = 72
# Papel algo cálido y mesa de madera clara.
_PAPER_TINT = (246, 241, 230)
_DESK = (150, 118, 86)


class PhotoProfile(StrEnum):
    BUENA = "buena"
    GIRO = "giro"
    DESENFOQUE = "desenfoque"
    SOMBRA = "sombra"
    POCA_LUZ = "poca_luz"


class Severity(StrEnum):
    LEVE = "leve"
    FUERTE = "fuerte"


@dataclass(frozen=True)
class _Settings:
    angle: float  # grados, en valor absoluto
    keystone: float  # fracción del ancho que se estrecha un lado
    blur: float  # radio del desenfoque gaussiano, en px de la foto
    light: float  # luz media (1 = la normal)
    contrast: float
    noise: float  # mezcla del ruido del sensor
    shadow: float  # oscuridad de la sombra (0 = sin sombra)
    quality: int  # calidad JPEG


_NORMAL = _Settings(
    angle=1.5, keystone=0.02, blur=0.8, light=1.0, contrast=1.0, noise=0.03, shadow=0.0, quality=85
)
_SETTINGS: dict[tuple[PhotoProfile, Severity], _Settings] = {
    (PhotoProfile.BUENA, Severity.LEVE): _NORMAL,
    (PhotoProfile.BUENA, Severity.FUERTE): _Settings(
        angle=3.0,
        keystone=0.04,
        blur=1.2,
        light=0.95,
        contrast=0.95,
        noise=0.05,
        shadow=0.0,
        quality=75,
    ),
    (PhotoProfile.GIRO, Severity.LEVE): _Settings(
        angle=6.0,
        keystone=0.07,
        blur=0.8,
        light=1.0,
        contrast=1.0,
        noise=0.03,
        shadow=0.0,
        quality=85,
    ),
    (PhotoProfile.GIRO, Severity.FUERTE): _Settings(
        angle=12.0,
        keystone=0.14,
        blur=0.8,
        light=1.0,
        contrast=1.0,
        noise=0.03,
        shadow=0.0,
        quality=85,
    ),
    (PhotoProfile.DESENFOQUE, Severity.LEVE): _Settings(
        angle=1.5,
        keystone=0.02,
        blur=2.5,
        light=1.0,
        contrast=1.0,
        noise=0.03,
        shadow=0.0,
        quality=85,
    ),
    (PhotoProfile.DESENFOQUE, Severity.FUERTE): _Settings(
        angle=1.5,
        keystone=0.02,
        blur=5.0,
        light=1.0,
        contrast=1.0,
        noise=0.03,
        shadow=0.0,
        quality=85,
    ),
    (PhotoProfile.SOMBRA, Severity.LEVE): _Settings(
        angle=1.5,
        keystone=0.02,
        blur=0.8,
        light=1.0,
        contrast=1.0,
        noise=0.03,
        shadow=0.35,
        quality=85,
    ),
    (PhotoProfile.SOMBRA, Severity.FUERTE): _Settings(
        angle=1.5,
        keystone=0.02,
        blur=0.8,
        light=1.0,
        contrast=1.0,
        noise=0.03,
        shadow=0.65,
        quality=85,
    ),
    (PhotoProfile.POCA_LUZ, Severity.LEVE): _Settings(
        angle=1.5,
        keystone=0.02,
        blur=1.0,
        light=0.6,
        contrast=0.75,
        noise=0.10,
        shadow=0.0,
        quality=80,
    ),
    (PhotoProfile.POCA_LUZ, Severity.FUERTE): _Settings(
        angle=1.5,
        keystone=0.02,
        blur=1.2,
        light=0.35,
        contrast=0.55,
        noise=0.20,
        shadow=0.0,
        quality=70,
    ),
}


def photo_seed(seed: int, document_id: str, profile: PhotoProfile, severity: Severity) -> int:
    """Semilla estable de las fotos de un documento con un perfil (no depende de ``hash()``)."""
    key = f"{seed}:{document_id}:{profile.value}:{severity.value}".encode()
    return int.from_bytes(hashlib.sha256(key).digest()[:8], "big")


def photograph_pdf(
    pdf: bytes, *, seed: int, profile: PhotoProfile, severity: Severity = Severity.LEVE
) -> list[bytes]:
    """Una foto JPEG por página de ``pdf``, con el perfil y el grado pedidos."""
    rng = random.Random(seed)  # noqa: S311 - ruido de imagen, no criptografía
    settings = _SETTINGS[(profile, severity)]
    return [_photograph(page, rng, settings) for page in _rasterize(pdf)]


def _rasterize(pdf: bytes) -> list[Image.Image]:
    document = pdfium.PdfDocument(pdf)
    pages: list[Image.Image] = []
    try:
        for index in range(len(document)):
            page = document[index]
            bitmap = page.render(scale=PAGE_DPI / _POINTS_PER_INCH)
            image: Image.Image = bitmap.to_pil()
            pages.append(image.convert("RGB").copy())
            bitmap.close()
            page.close()
    finally:
        document.close()
    return pages


def _photograph(page: Image.Image, rng: random.Random, settings: _Settings) -> bytes:
    paper = ImageChops.multiply(page, Image.new("RGB", page.size, _PAPER_TINT))
    image = _place_on_desk(paper, rng, settings)
    image = _light(image, rng, settings)
    if settings.shadow:
        image = _shadow(image, rng, settings.shadow)
    image = image.filter(ImageFilter.GaussianBlur(settings.blur))
    image = _sensor_noise(image, rng, settings.noise)
    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=settings.quality, optimize=False)
    return buffer.getvalue()


def _place_on_desk(paper: Image.Image, rng: random.Random, settings: _Settings) -> Image.Image:
    """La hoja sobre la mesa, girada y en perspectiva, ocupando ~85 % de la altura."""
    width, height = PHOTO_SIZE
    page_w, page_h = paper.size
    scale = 0.85 * height / page_h
    half_w, half_h = page_w * scale / 2, page_h * scale / 2
    center = (width / 2 + rng.uniform(-60, 60), height / 2 + rng.uniform(-60, 60))
    # Perspectiva: un lado más estrecho. Esquinas: arriba izquierda, arriba
    # derecha, abajo derecha y abajo izquierda; arriba y abajo se estrechan en
    # horizontal, izquierda y derecha en vertical.
    narrow = rng.choice((((0, 1), True), ((2, 3), True), ((0, 3), False), ((1, 2), False)))
    shrink = settings.keystone * half_w
    corners = [(-half_w, -half_h), (half_w, -half_h), (half_w, half_h), (-half_w, half_h)]
    adjusted: list[tuple[float, float]] = []
    for index, (x, y) in enumerate(corners):
        if index in narrow[0] and narrow[1]:
            adjusted.append((x - math.copysign(shrink, x), y))
        elif index in narrow[0]:
            adjusted.append((x, y - math.copysign(shrink, y)))
        else:
            adjusted.append((x, y))
    angle = settings.angle * rng.choice((-1, 1)) * rng.uniform(0.6, 1.0)
    rotated = [_rotate(point, angle) for point in adjusted]
    # Ajuste para que la hoja no se salga de la foto con el giro.
    extent_x = max(abs(x) for x, _ in rotated)
    extent_y = max(abs(y) for _, y in rotated)
    fit = min(1.0, (width / 2 - 40) / extent_x, (height / 2 - 40) / extent_y)
    target = [(center[0] + x * fit, center[1] + y * fit) for x, y in rotated]
    source = [
        (0.0, 0.0),
        (float(page_w), 0.0),
        (float(page_w), float(page_h)),
        (0.0, float(page_h)),
    ]
    coefficients = _perspective_coefficients(target, source)
    warped = paper.transform(
        PHOTO_SIZE, Image.Transform.PERSPECTIVE, coefficients, Image.Resampling.BICUBIC
    )
    mask = Image.new("L", paper.size, 255).transform(
        PHOTO_SIZE, Image.Transform.PERSPECTIVE, coefficients, Image.Resampling.BILINEAR
    )
    desk = _desk(rng)
    desk.paste(warped, (0, 0), mask)
    return desk


def _desk(rng: random.Random) -> Image.Image:
    """Mesa de madera: color liso con vetas horizontales suaves."""
    width, height = PHOTO_SIZE
    small = Image.new("RGB", (width // 20, height // 20), _DESK)
    draw = ImageDraw.Draw(small)
    for y in range(small.size[1]):
        shade = rng.randint(-14, 14)
        draw.line([(0, y), (small.size[0], y)], fill=tuple(c + shade for c in _DESK))
    return small.resize(PHOTO_SIZE, Image.Resampling.BILINEAR)


def _rotate(point: tuple[float, float], degrees: float) -> tuple[float, float]:
    radians = math.radians(degrees)
    cos, sin = math.cos(radians), math.sin(radians)
    x, y = point
    return (x * cos - y * sin, x * sin + y * cos)


def _perspective_coefficients(
    target: list[tuple[float, float]], source: list[tuple[float, float]]
) -> tuple[float, ...]:
    """Los 8 coeficientes de Pillow que llevan cada punto de la foto a la hoja.

    Pillow pide, para cada píxel ``(x, y)`` de la salida, de dónde sale en la
    entrada: ``((a·x + b·y + c) / (g·x + h·y + 1), (d·x + e·y + f) / (g·x + h·y + 1))``.
    Son 8 ecuaciones lineales, dos por esquina, resueltas por Gauss.
    """
    rows: list[list[float]] = []
    for (x, y), (u, v) in zip(target, source, strict=True):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y, u])
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y, v])
    return tuple(_solve(rows))


def _solve(rows: list[list[float]]) -> list[float]:
    size = len(rows)
    for col in range(size):
        pivot = max(range(col, size), key=lambda row: abs(rows[row][col]))
        rows[col], rows[pivot] = rows[pivot], rows[col]
        for row in range(size):
            if row != col:
                factor = rows[row][col] / rows[col][col]
                rows[row] = [a - factor * b for a, b in zip(rows[row], rows[col], strict=True)]
    return [rows[row][size] / rows[row][row] for row in range(size)]


def _light(image: Image.Image, rng: random.Random, settings: _Settings) -> Image.Image:
    """Luz desigual: más clara hacia un lado, y el brillo y el contraste del perfil."""
    width, height = image.size
    # Más grande que la foto y recortado al centro: girado, no deja esquinas sin luz.
    side = math.ceil(math.hypot(width, height))
    gradient = Image.linear_gradient("L").resize((side, side), Image.Resampling.BILINEAR)
    gradient = gradient.rotate(rng.uniform(0, 360), resample=Image.Resampling.BILINEAR)
    left, top = (side - width) // 2, (side - height) // 2
    gradient = gradient.crop((left, top, left + width, top + height))
    # De 0,82 a 1: la parte más oscura recibe un 18 % menos de luz.
    falloff = gradient.point(lambda value: 209 + value * 46 // 255)
    lit = ImageChops.multiply(image, Image.merge("RGB", (falloff, falloff, falloff)))
    lit = ImageEnhance.Brightness(lit).enhance(settings.light)
    return ImageEnhance.Contrast(lit).enhance(settings.contrast)


def _shadow(image: Image.Image, rng: random.Random, darkness: float) -> Image.Image:
    """Sombra de bordes suaves sobre una esquina de la hoja, como la del móvil o la mano."""
    width, height = image.size
    mask = Image.new("L", image.size, 255)
    draw = ImageDraw.Draw(mask)
    x0 = rng.uniform(0.35, 0.6) * width
    y0 = rng.uniform(0.35, 0.6) * height
    corner = rng.choice(((0, 0), (width, 0), (width, height), (0, height)))
    points = [corner, (x0, corner[1]), (x0 + rng.uniform(-200, 200), y0), (corner[0], y0)]
    draw.polygon(points, fill=round(255 * (1 - darkness)))
    mask = mask.filter(ImageFilter.GaussianBlur(60))
    return ImageChops.multiply(image, Image.merge("RGB", (mask, mask, mask)))


def _sensor_noise(image: Image.Image, rng: random.Random, amount: float) -> Image.Image:
    """Ruido de cada canal, sembrado (``Image.effect_noise`` usa el ``rand()`` de C)."""
    size = image.size[0] * image.size[1]
    noise = Image.merge(
        "RGB", tuple(Image.frombytes("L", image.size, rng.randbytes(size)) for _ in range(3))
    )
    return Image.blend(image, noise, amount)
