"""Generador de datos sintéticos de Kapataz (ADR-020, Bloque 3).

Uso, desde ``backend/``::

    uv run python tools/gen_synthetic.py                  # escribe en la raíz del repo
    uv run python tools/gen_synthetic.py --seed 7 --out /tmp/demo
    uv run python tools/gen_synthetic.py --check          # falla si no coincide
    uv run python tools/gen_synthetic.py --lote reserva   # solo el lote de reserva

Genera tres lotes, cada uno con su manifiesto:

- el de ajuste (``--seed``): los PDF en ``samples/<profesional>/`` y su verdad de
  referencia en ``evals/extraction/<profesional>/``, con el esquema y el manifiesto;
- el de reserva de RNF-17 (``--holdout-seed``, ``synthetic.holdout``): los PDF en
  ``samples/holdout/<profesional>/`` y, en ``evals/privacy/holdout/``, su verdad de
  referencia, los textos libres, las cuentas de evaluación y el manifiesto. No se usa
  para ajustar la seudonimización: si se ajusta mirándolo, se cambia la semilla;
- el de compras (con la semilla del de ajuste, ``synthetic.purchases``): documentos de
  proveedores en ``samples/purchases/<profesional>/`` y su verdad de referencia, las
  cuentas y el manifiesto en ``evals/purchases/`` (Bloque 9b, RN-14).

Al final (``--lote demo`` o ``todos``) escribe además los
datos de ejemplo que lleva la app (``demo_export``), que salen de los dos.

La API de datos pura, para ``seed_demo.py``, es ``synthetic.build.build_dataset``.

``--check`` regenera en memoria y compara con lo versionado: el manifiesto
(cabecera, resumen y el mismo conjunto de rutas), cada fichero de disco con su
``sha256``, los JSON byte a byte, cada PDF por el ``content_sha256`` del fichero
entero de disco (con la estructura validada: sin actualizaciones incrementales,
cifrado ni filtros raros) y los escaneados, además, por sus metadatos, la fuente
que declaran y la imagen de cada página (``synthetic.output.check_lot``). Sale con 1
si hay diferencias.
"""

import argparse
import sys
import time
from pathlib import Path

from demo_export import check_demo, write_demo
from synthetic.build import DEFAULT_SEED, build_dataset
from synthetic.holdout import HOLDOUT_SEED, build_holdout
from synthetic.output import (
    HOLDOUT,
    PURCHASES,
    LotOutput,
    check_lot,
    holdout_output,
    main_output,
    purchases_output,
    render_all,
    write_lot,
)
from synthetic.purchases import build_purchases

REPO_ROOT = Path(__file__).resolve().parents[2]
_LOTS = ("ajuste", "reserva", "compras", "demo", "todos")


def _outputs(lot: str, seed: int, holdout_seed: int) -> list[LotOutput]:
    outputs: list[LotOutput] = []
    if lot in {"ajuste", "todos"}:
        dataset = build_dataset(seed)
        outputs.append(main_output(dataset, render_all(dataset)))
    if lot in {"reserva", "todos"}:
        holdout = build_holdout(holdout_seed)
        outputs.append(holdout_output(holdout, render_all(holdout.dataset, lot=HOLDOUT)))
    if lot in {"compras", "todos"}:
        purchases = build_purchases(seed)
        rendered = render_all(purchases.dataset, lot=PURCHASES)
        outputs.append(purchases_output(purchases, rendered))
    return outputs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--seed", type=int, default=DEFAULT_SEED, help="semilla de ajuste y de compras"
    )
    parser.add_argument(
        "--holdout-seed",
        type=int,
        default=HOLDOUT_SEED,
        help="semilla del lote de reserva de RNF-17",
    )
    parser.add_argument("--lote", choices=_LOTS, default="todos", help="qué lote generar")
    parser.add_argument("--out", type=Path, default=REPO_ROOT, help="raíz de la salida")
    parser.add_argument("--check", action="store_true", help="compara con lo versionado")
    args = parser.parse_args(argv)
    started = time.perf_counter()
    root: Path = args.out.resolve()
    failed = False
    for out in _outputs(args.lote, args.seed, args.holdout_seed):
        name = f"Lote de {out.lot.name}"
        if args.check:
            problems = check_lot(root, out)
            for problem in problems:
                print(problem, file=sys.stderr)
            print(
                f"{name}: {len(out.rendered)} documentos comprobados, {len(problems)} diferencias."
            )
            failed |= bool(problems)
            continue
        write_lot(root, out)
        size = sum(len(item.pdf) for item in out.rendered)
        print(f"{name}: {len(out.rendered)} documentos, {size / 1_000_000:.2f} MB de PDF.")
    # Salen de los otros dos lotes, ya en el disco.
    if args.lote in {"demo", "todos"}:
        dataset = build_dataset(args.seed)
        if args.check:
            problems = check_demo(root, dataset)
            for problem in problems:
                print(problem, file=sys.stderr)
            print(f"Datos de ejemplo de la app: {len(problems)} diferencias.")
            failed |= bool(problems)
        else:
            write_demo(root, dataset)
            print("Datos de ejemplo de la app.")
    if not args.check:
        print(f"En {time.perf_counter() - started:.1f} s.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
