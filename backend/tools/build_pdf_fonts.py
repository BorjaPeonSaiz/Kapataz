"""Genera los TTF que incrusta el PDF desde las fuentes de la web (docs/07 §10.1 y §10.6).

No forma parte de la app ni de sus dependencias: se lanza a mano si cambian
las fuentes de ``frontend/package.json``, desde ``backend/``::

    uv run --no-project --python 3.12 --with fonttools==4.69.1 --with brotli==1.2.1 \
        python tools/build_pdf_fonts.py

- Une el subconjunto latino y el latino ampliado (nombres rumanos, polacos…).
- De Inter, que es variable, saca los pesos 400, 600 y 700.
- Deja las cifras tabulares de Inter (``tnum``) como predeterminadas, porque
  ReportLab no aplica funciones de OpenType y los importes no alinearían.
"""

import tempfile
from pathlib import Path

from fontTools import subset
from fontTools.merge import Merger
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

BACKEND = Path(__file__).resolve().parents[1]
OUT = BACKEND / "src/kapataz/infrastructure/pdf/fonts"
MODULES = BACKEND.parent / "frontend" / "node_modules"
INTER = MODULES / "@fontsource-variable/inter/files"
POPPINS = MODULES / "@fontsource/poppins/files"
PARTS = ("latin", "latin-ext")


def tabular_digits(font: TTFont) -> None:
    table = font["GSUB"].table
    lookups = {
        index
        for record in table.FeatureList.FeatureRecord
        if record.FeatureTag == "tnum"
        for index in record.Feature.LookupListIndex
    }
    swaps: dict[str, str] = {}
    for index in lookups:
        for sub in table.LookupList.Lookup[index].SubTable:
            swaps |= getattr(getattr(sub, "ExtSubTable", sub), "mapping", {})
    for cmap in font["cmap"].tables:
        for code, name in cmap.cmap.items():
            cmap.cmap[code] = swaps.get(name, name)


def plain(font: TTFont) -> TTFont:
    """Solo los glifos del ``cmap``: sin tablas de OpenType ni variantes."""
    options = subset.Options()
    options.layout_features = []
    options.hinting = False
    options.notdef_outline = True
    options.name_IDs = [0, 1, 2, 3, 4, 5, 6, 13, 14]
    subsetter = subset.Subsetter(options)
    subsetter.populate(unicodes=list(font.getBestCmap()))
    subsetter.subset(font)
    return font


def build(name: str, parts: list[TTFont]) -> None:
    family, _, style = name.partition("-")
    with tempfile.TemporaryDirectory() as folder:
        paths = []
        for index, part in enumerate(parts):
            path = Path(folder) / f"{index}.ttf"
            part.flavor = None
            part.save(path)
            paths.append(str(path))
        merged = Merger().merge(paths)
    names = merged["name"]
    for id_, value in (
        (1, f"{family} {style}"),
        (2, "Regular"),
        (4, f"{family} {style}"),
        (6, name),
    ):
        names.setName(value, id_, 3, 1, 0x409)
    merged.save(OUT / f"{name}.ttf")


for style, weight in (("Regular", 400), ("SemiBold", 600), ("Bold", 700)):
    fonts = []
    for part in PARTS:
        font = TTFont(INTER / f"inter-{part}-wght-normal.woff2")
        font = instancer.instantiateVariableFont(font, {"wght": weight})
        tabular_digits(font)
        fonts.append(plain(font))
    build(f"Inter-{style}", fonts)

for style, weight in (("SemiBold", 600), ("Bold", 700)):
    build(
        f"Poppins-{style}",
        [plain(TTFont(POPPINS / f"poppins-{part}-{weight}-normal.woff2")) for part in PARTS],
    )
