"""Todo módulo de ``tools/`` tiene un contrato que impide a la app importarlo (R6-15).

``tools/`` no es un paquete de ``kapataz``: import-linter ve sus módulos como
paquetes externos, con el nombre con el que se importan (``agent_dataset``,
``synthetic``…), y solo los vigila si un contrato los nombra. Una herramienta
nueva sin contrato quedaría fuera sin que nada avise; esta prueba es el aviso.
"""

import tomllib
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[3]

pytestmark = pytest.mark.infra("contratos de import-linter de tools/ (ADR-001, ADR-020)")


def _tool_modules() -> set[str]:
    tools = BACKEND / "tools"
    modules = {path.stem for path in tools.glob("*.py")}
    packages = {path.parent.name for path in tools.glob("*/__init__.py")}
    return modules | packages


def _forbidden_to_the_app() -> set[str]:
    config = tomllib.loads((BACKEND / "pyproject.toml").read_text(encoding="utf-8"))
    forbidden: set[str] = set()
    for contract in config["tool"]["importlinter"]["contracts"]:
        if contract["type"] == "forbidden" and contract.get("source_modules") == ["kapataz"]:
            forbidden.update(contract["forbidden_modules"])
    return forbidden


def test_la_app_no_puede_importar_ninguna_herramienta():
    modules = _tool_modules()
    assert {"agent_dataset", "measure_agent", "synthetic"} <= modules
    assert modules - _forbidden_to_the_app() == set()


def test_las_pruebas_y_los_arneses_de_evaluacion_tambien_quedan_fuera():
    # «tests» cubre tests/evals (RecordingLlm y RecordingChat, docs/04 §3.3).
    assert "tests" in _forbidden_to_the_app()
