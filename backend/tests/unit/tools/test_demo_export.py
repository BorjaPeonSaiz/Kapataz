"""Los JSON que lleva la app son los que daría ahora el generador (RF-CF-04, ADR-020)."""

from pathlib import Path

import pytest

from demo_export import check_demo, write_demo
from demo_history import REPO_ROOT
from kapataz.application.use_cases.demo_space import DemoTrade
from synthetic.model import Trade

pytestmark = pytest.mark.req("RF-CF-04")


def test_los_datos_de_la_app_estan_al_dia(dataset):
    assert check_demo(REPO_ROOT, dataset) == []


def test_los_oficios_de_la_app_son_los_del_generador():
    assert {trade.value for trade in DemoTrade} == {trade.value for trade in Trade}


def test_la_comprobacion_ve_un_fichero_cambiado_y_uno_que_falta(tmp_path, dataset, monkeypatch):
    files = {Path(name): b"{}" for name in ("a.json", "b.json")}
    monkeypatch.setattr("demo_export.demo_files", lambda _root, _dataset: files)
    write_demo(tmp_path, dataset)
    assert check_demo(tmp_path, dataset) == []
    (tmp_path / "a.json").write_bytes(b"[]")
    (tmp_path / "b.json").unlink()
    assert [problem.split(":")[0] for problem in check_demo(tmp_path, dataset)] == [
        "a.json",
        "b.json",
    ]
