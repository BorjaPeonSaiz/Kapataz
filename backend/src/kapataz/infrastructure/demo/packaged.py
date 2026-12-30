"""Los datos de ejemplo que lleva la app: un JSON por oficio y sus PDF (ADR-020, decisión 7).

Los JSON van dentro del paquete, en ``data/``, y los escribe
``tools/gen_synthetic.py``. Los PDF solo están una vez en el repositorio, en
``samples/`` (ADR-020), así que la imagen los lleva aparte, en
``DEMO_FILES_DIR``: al construirla, esta orden copia los que se cargan y ninguno
más, y falla si alguno falta o no es el suyo::

    python -m kapataz.infrastructure.demo.packaged <samples> <destino>
"""

import json
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Final

from kapataz.application.use_cases.demo_space import DemoContent, DemoTrade, start_of_day
from kapataz.domain.accounts.model import TenantId
from kapataz.infrastructure.demo.content import demo_content
from kapataz.infrastructure.demo.documents import history_document, read_pdf
from kapataz.infrastructure.demo.json_fields import Json, day, items, mapping, shape, text

DATA_DIR: Final = Path(__file__).resolve().parent / "data"


class PackagedDemoDataset:
    """``DemoDatasetPort`` con los ficheros de la app."""

    def __init__(self, files_dir: Path) -> None:
        self._files_dir = files_dir

    def content(self, trade: DemoTrade, tenant_id: TenantId) -> DemoContent:
        data = read_data(trade)
        since = day(data.get("since"), "since")
        if since is None:
            raise shape("since")
        documents = [
            history_document(
                entry,
                label=file,
                name=text(entry.get("name"), "documents.name"),
                content=content,
                # La carga le pone su hora (``demo_space_loader``).
                created_at=start_of_day(since),
            )
            for entry, file, content in _files(data, self._files_dir)
        ]
        return demo_content(data, tenant_id, documents)


def read_data(trade: DemoTrade) -> Json:
    path = DATA_DIR / f"{trade.value}.json"
    return mapping(json.loads(path.read_text(encoding="utf-8")), path.name)


def _files(data: Json, files_dir: Path) -> Iterator[tuple[Json, str, bytes]]:
    for value in items(data.get("documents"), "documents"):
        entry = mapping(value, "documents")
        file = text(entry.get("file"), "documents.file")
        yield entry, file, read_pdf(files_dir, file, text(entry.get("sha256"), "documents.sha256"))


def copy_files(source: Path, target: Path) -> int:
    """Copia de ``source`` los PDF de los datos de ejemplo, comprobados, y dice cuántos son."""
    copied = 0
    for trade in DemoTrade:
        for _, file, content in _files(read_data(trade), source):
            path = target / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            copied += 1
    return copied


def main(argv: Sequence[str]) -> int:
    source, target = argv
    sys.stdout.write(f"PDF de ejemplo: {copy_files(Path(source), Path(target))}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
