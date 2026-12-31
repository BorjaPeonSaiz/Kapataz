"""Pruebas de ``tools/traceability.py`` con especificaciones y suites de ejemplo.

Ningún RF, RN ni RNF de la especificación trata de la trazabilidad de las
pruebas, así que estas llevan el marcador ``infra`` en todo el módulo.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from types import ModuleType

pytestmark = pytest.mark.infra("herramienta de trazabilidad (tools/traceability.py)")

TOOL = Path(__file__).resolve().parents[3] / "tools" / "traceability.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("kapataz_traceability", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tr = _load_tool()
# La lista real, antes de que el fixture la vacíe para la especificación de ejemplo.
REAL_PARTIAL = dict(tr.PARTIAL_COVERAGE)
REAL_CI = tuple(tr.CI_COVERAGE)

SPEC = """\
# Especificación de ejemplo

| ID | Historia | Requisitos |
|---|---|---|
| HU-01 | Como autónomo, quiero importar mis PDF. | RF-IN-01 |

| ID | Requisito |
|---|---|
| RF-IN-01 | Importar PDF. |
| RF-CO-01 | Consultar. |
| RN-01 | Importes en Decimal. |
| RN-F-01 | Numeración correlativa. |
| RNF-01 | Privacidad. |

Texto que menciona RF-XX-99 fuera de una tabla.

| Término | Referencia |
|---|---|
| Cuenta | RF-IN-01 en la segunda columna |
"""

ALL_OWASP = ", ".join(f'"{c}"' for c in tr.OWASP_CATEGORIES)


@pytest.fixture(autouse=True)
def _sin_cobertura_parcial_real(monkeypatch: pytest.MonkeyPatch) -> None:
    """La especificación de ejemplo no tiene los IDs de la lista real de cobertura parcial.

    Tampoco usa la lista real de cobertura por CI: cada prueba declara la suya.
    """
    monkeypatch.setattr(tr, "PARTIAL_COVERAGE", {})
    monkeypatch.setattr(tr, "CI_COVERAGE", ())


def _write_suite(tmp_path: Path, tests: dict[str, str], spec: str = SPEC) -> list[str]:
    """Escribe la especificación y las pruebas y devuelve los argumentos de la CLI."""
    spec_path = tmp_path / "docs" / "01-especificacion.md"
    spec_path.parent.mkdir(parents=True)
    spec_path.write_text(spec, encoding="utf-8")
    tests_dir = tmp_path / "backend" / "tests"
    for name, source in tests.items():
        path = tests_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    return [
        "--spec",
        str(spec_path),
        "--tests",
        str(tests_dir),
        "--frontend",
        str(tmp_path / "frontend"),
    ]


def _markers(source: str) -> set[tuple[str, str, str]]:
    scan = tr.scan_python_source(source, "tests/test_x.py")
    assert scan.errors == []
    return {(m.kind, m.value, m.test) for m in scan.markers}


def test_lee_los_ids_de_las_filas_de_tabla() -> None:
    spec = tr.parse_spec(SPEC)

    assert spec.requirements == ("RF-IN-01", "RF-CO-01", "RN-01", "RN-F-01", "RNF-01")
    assert spec.user_stories == ("HU-01",)
    assert spec.duplicates == ()


def test_detecta_ids_repetidos_en_la_especificacion() -> None:
    spec = tr.parse_spec(SPEC + "| RN-01 | Otra vez. |\n")

    assert spec.duplicates == ("RN-01",)
    report = tr.build_report(spec, tr.Scan(), "spec")
    assert report.failures(strict=False) == ["1 errores de análisis"]


def test_la_especificacion_real_no_tiene_filas_sin_leer() -> None:
    text = tr.DEFAULT_SPEC.read_text(encoding="utf-8")
    id_like_rows = re.findall(r"^\|\s*(?:HU|RF|RN|RNF)-\S*\s*\|", text, flags=re.MULTILINE)

    spec = tr.parse_spec(text)

    assert spec.duplicates == ()
    assert len(spec.requirements) + len(spec.user_stories) == len(id_like_rows)
    assert {tr.family(r) for r in spec.requirements} == {"RF", "RN", "RNF"}


def test_marcadores_en_funcion_con_varios_ids() -> None:
    source = """
import pytest

@pytest.mark.req("RF-IN-01", "RN-F-01")
@pytest.mark.owasp("A01")
def test_importa() -> None: ...
"""
    assert _markers(source) == {
        ("req", "RF-IN-01", "tests/test_x.py::test_importa"),
        ("req", "RN-F-01", "tests/test_x.py::test_importa"),
        ("owasp", "A01", "tests/test_x.py::test_importa"),
    }


def test_marcadores_en_clase_y_pytestmark_de_clase() -> None:
    source = """
from pytest import mark

@mark.req("RF-CO-01")
class TestConsulta:
    pytestmark = [mark.owasp("LLM01")]

    def test_responde(self) -> None: ...

    @mark.req("RN-01")
    async def test_importes(self) -> None: ...
"""
    assert _markers(source) == {
        ("req", "RF-CO-01", "tests/test_x.py::TestConsulta"),
        ("owasp", "LLM01", "tests/test_x.py::TestConsulta"),
        ("req", "RN-01", "tests/test_x.py::TestConsulta::test_importes"),
    }
    assert tr.scan_python_source(source, "tests/test_x.py").untagged == []


def test_marcadores_en_pytestmark_de_modulo_y_en_param() -> None:
    source = """
import pytest

pytestmark = pytest.mark.req("RNF-01")
pytestmark += [pytest.mark.owasp("A02")]

@pytest.mark.parametrize("n", [pytest.param(1, marks=pytest.mark.req("RN-01"))])
def test_parametrizada(n: int) -> None: ...

def test_sin_marcador_propio() -> None: ...
"""
    scan = tr.scan_python_source(source, "tests/test_x.py")

    assert {(m.kind, m.value, m.test) for m in scan.markers} == {
        ("req", "RNF-01", "tests/test_x.py"),
        ("owasp", "A02", "tests/test_x.py"),
        ("req", "RN-01", "tests/test_x.py::test_parametrizada"),
    }
    assert scan.untagged == []


def test_informa_de_las_pruebas_sin_marcador_req() -> None:
    source = """
import pytest

@pytest.mark.owasp("A01")
def test_solo_owasp() -> None: ...

class TestSinMarcador:
    def test_metodo(self) -> None: ...

class Ayudante:
    def test_no_es_prueba(self) -> None: ...

def ayudante() -> None: ...
"""
    scan = tr.scan_python_source(source, "tests/test_x.py")

    assert scan.untagged == [
        "tests/test_x.py::test_solo_owasp",
        "tests/test_x.py::TestSinMarcador::test_metodo",
    ]


def test_argumento_no_literal_es_un_error() -> None:
    source = """
import pytest
ID = "RN-01"

@pytest.mark.req(ID)
def test_a() -> None: ...

@pytest.mark.req()
def test_b() -> None: ...
"""
    scan = tr.scan_python_source(source, "tests/test_x.py")

    assert len(scan.errors) == 2
    assert "no es una cadena literal" in scan.errors[0]


def test_fichero_que_no_se_puede_analizar_es_un_error() -> None:
    scan = tr.scan_python_source("def test_(:\n", "tests/test_x.py")

    assert len(scan.errors) == 1
    assert "no se puede analizar" in scan.errors[0]


def test_check_falla_si_una_prueba_cita_un_id_inexistente(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = _write_suite(
        tmp_path,
        {
            "unit/test_a.py": (
                "import pytest\n\n"
                '@pytest.mark.req("RF-IN-01")\ndef test_ok() -> None: ...\n\n'
                '@pytest.mark.req("RF-XX-99")\ndef test_mal() -> None: ...\n'
            )
        },
    )

    assert tr.main(args) == 0
    assert tr.main([*args, "--check"]) == 1
    out = capsys.readouterr().out
    assert 'req("RF-XX-99") en tests/unit/test_a.py::test_mal' in out
    assert "--check: falla" in out


def test_check_falla_si_una_prueba_cita_una_historia_de_usuario(tmp_path: Path) -> None:
    args = _write_suite(
        tmp_path,
        {"test_a.py": 'import pytest\n\n@pytest.mark.req("HU-01")\ndef test_a() -> None: ...\n'},
    )

    assert tr.main([*args, "--check"]) == 1


def test_check_falla_si_una_categoria_owasp_no_existe(tmp_path: Path) -> None:
    args = _write_suite(
        tmp_path,
        {
            "test_a.py": (
                'import pytest\n\n@pytest.mark.req("RN-01")\n@pytest.mark.owasp("A11")\n'
                "def test_a() -> None: ...\n"
            )
        },
    )

    assert tr.main([*args, "--check"]) == 1


def test_check_sin_strict_tolera_requisitos_sin_prueba(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = _write_suite(
        tmp_path,
        {"test_a.py": 'import pytest\n\n@pytest.mark.req("RN-01")\ndef test_a() -> None: ...\n'},
    )

    assert tr.main([*args, "--check"]) == 0
    out = capsys.readouterr().out
    assert "Requisitos con prueba (1 de 5)" in out
    assert "Requisitos sin prueba (4)" in out
    assert "--check: correcto" in out


def test_strict_falla_si_falta_prueba_de_un_requisito(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = _write_suite(
        tmp_path,
        {
            "test_a.py": (
                'import pytest\n\n@pytest.mark.req("RF-IN-01", "RF-CO-01", "RN-01", "RN-F-01")\n'
                f"@pytest.mark.owasp({ALL_OWASP})\ndef test_a() -> None: ...\n"
            )
        },
    )

    assert tr.main([*args, "--check", "--strict"]) == 1
    assert "1 requisitos sin prueba" in capsys.readouterr().out


def test_strict_falla_si_falta_una_categoria_owasp(tmp_path: Path) -> None:
    sin_a05 = ", ".join(f'"{c}"' for c in tr.OWASP_CATEGORIES if c != "A05")
    args = _write_suite(
        tmp_path,
        {
            "test_a.py": (
                "import pytest\n\n"
                '@pytest.mark.req("RF-IN-01", "RF-CO-01", "RN-01", "RN-F-01", "RNF-01")\n'
                f"@pytest.mark.owasp({sin_a05})\ndef test_a() -> None: ...\n"
            )
        },
    )

    assert tr.main([*args, "--check"]) == 0
    assert tr.main([*args, "--check", "--strict"]) == 1


def test_strict_pasa_con_todo_cubierto(tmp_path: Path) -> None:
    args = _write_suite(
        tmp_path,
        {
            "test_a.py": (
                "import pytest\n\n"
                '@pytest.mark.req("RF-IN-01", "RF-CO-01", "RN-01", "RN-F-01", "RNF-01")\n'
                f"@pytest.mark.owasp({ALL_OWASP})\ndef test_a() -> None: ...\n"
            )
        },
    )

    assert tr.main([*args, "--check", "--strict"]) == 0


def test_strict_sin_check_es_un_error_de_uso(tmp_path: Path) -> None:
    args = _write_suite(tmp_path, {})

    with pytest.raises(SystemExit) as exc:
        tr.main([*args, "--strict"])

    assert exc.value.code == 2


def test_salida_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = _write_suite(
        tmp_path,
        {"test_a.py": 'import pytest\n\n@pytest.mark.req("RF-ZZ-01")\ndef test_a() -> None: ...\n'},
    )

    assert tr.main([*args, "--json", "--check"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["user_stories"] == ["HU-01"]
    assert len(data["uncovered"]) == 5
    assert data["unknown"][0]["value"] == "RF-ZZ-01"
    assert data["check"]["ok"] is False


def test_lee_la_convencion_del_frontend(tmp_path: Path) -> None:
    frontend = tmp_path / "frontend"
    (frontend / "e2e").mkdir(parents=True)
    (frontend / "src" / "api").mkdir(parents=True)
    (frontend / "node_modules" / "x").mkdir(parents=True)
    (frontend / "e2e" / "chat.spec.ts").write_text(
        "test('envía el mensaje req(\"RF-CO-01\")', async () => {})\n"
        "test('acceso', { annotation: { type: 'req', description: 'RN-01' } }, async () => {})\n",
        encoding="utf-8",
    )
    # Forma de las pruebas de Vitest: título entre comillas dobles e ID entre simples.
    (frontend / "src" / "api" / "client.test.ts").write_text(
        "it(\"envía el token req('RF-AC-01') owasp('A01')\", async () => {})\n"
        'it("sin marcador [RNF-10]", () => {})\n',
        encoding="utf-8",
    )
    (frontend / "node_modules" / "x" / "lib.spec.ts").write_text(
        "test('ajeno req(\"RF-XX-99\")', () => {})\n", encoding="utf-8"
    )

    scan = tr.scan_frontend(frontend)

    assert {(m.kind, m.value, m.test) for m in scan.markers} == {
        ("req", "RF-CO-01", "frontend/e2e/chat.spec.ts:1"),
        ("req", "RN-01", "frontend/e2e/chat.spec.ts:2"),
        ("req", "RF-AC-01", "frontend/src/api/client.test.ts:1"),
        ("owasp", "A01", "frontend/src/api/client.test.ts:1"),
    }
    assert tr.scan_frontend(tmp_path / "no-existe").markers == []


# --- Marcador infra -------------------------------------------------------------


def test_infra_en_funcion_clase_y_modulo_se_lista_aparte_con_su_motivo() -> None:
    source = """
import pytest
from pytest import mark

@pytest.mark.infra("doble FakeLlm")
@pytest.mark.owasp("A09")
def test_doble() -> None: ...

@mark.infra("relojes")
class TestRelojes:
    def test_uno(self) -> None: ...

    @pytest.mark.parametrize("n", [1, 2])
    def test_dos(self, n: int) -> None: ...

@pytest.mark.req("RN-01")
def test_con_requisito() -> None: ...
"""
    scan = tr.scan_python_source(source, "tests/test_x.py")

    assert scan.errors == []
    assert scan.untagged == []
    assert scan.infra == [
        tr.InfraUse("tests/test_x.py::test_doble", "doble FakeLlm"),
        tr.InfraUse("tests/test_x.py::TestRelojes::test_uno", "relojes"),
        tr.InfraUse("tests/test_x.py::TestRelojes::test_dos", "relojes"),
    ]
    # El motivo no es un identificador: no entra en la matriz.
    assert {(m.kind, m.value) for m in scan.markers} == {("owasp", "A09"), ("req", "RN-01")}

    module = tr.scan_python_source(
        'import pytest\n\npytestmark = pytest.mark.infra("migraciones")\n\n'
        "def test_a() -> None: ...\n",
        "tests/test_m.py",
    )
    assert module.infra == [tr.InfraUse("tests/test_m.py::test_a", "migraciones")]


@pytest.mark.parametrize(
    "marker",
    [
        "pytest.mark.infra()",
        'pytest.mark.infra("")',
        'pytest.mark.infra("   ")',
        "pytest.mark.infra(MOTIVO)",
        'pytest.mark.infra("a", "b")',
        'pytest.mark.infra(motivo="a")',
    ],
)
def test_infra_sin_un_motivo_literal_es_un_error(marker: str) -> None:
    source = f'import pytest\nMOTIVO = "x"\n\n@{marker}\ndef test_a() -> None: ...\n'

    scan = tr.scan_python_source(source, "tests/test_x.py")

    assert len(scan.errors) == 1
    assert "infra() necesita un único argumento" in scan.errors[0]
    assert scan.untagged == ["tests/test_x.py::test_a"]


def test_req_e_infra_a_la_vez_es_un_error_tambien_heredados() -> None:
    source = """
import pytest

pytestmark = pytest.mark.infra("herramienta")

@pytest.mark.req("RN-01")
def test_las_dos() -> None: ...

def test_solo_infra() -> None: ...
"""
    scan = tr.scan_python_source(source, "tests/test_x.py")

    assert scan.errors == ["tests/test_x.py::test_las_dos: lleva req e infra a la vez"]
    assert scan.infra == [tr.InfraUse("tests/test_x.py::test_solo_infra", "herramienta")]


def test_check_falla_si_una_prueba_no_lleva_req_ni_infra(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sin_marcador = _write_suite(
        tmp_path / "a",
        {
            "test_a.py": (
                'import pytest\n\n@pytest.mark.owasp("A01")\ndef test_solo_owasp() -> None: ...\n'
            )
        },
    )
    con_infra = _write_suite(
        tmp_path / "b",
        {"test_a.py": 'import pytest\n\n@pytest.mark.infra("SPA")\ndef test_spa() -> None: ...\n'},
    )

    assert tr.main(sin_marcador) == 0
    assert tr.main([*sin_marcador, "--check"]) == 1
    out = capsys.readouterr().out
    assert "Pruebas sin marcador req ni infra (1):" in out
    assert "tests/test_a.py::test_solo_owasp" in out
    assert "--check: falla: 1 pruebas sin marcador req ni infra" in out

    assert tr.main([*con_infra, "--check"]) == 0
    out = capsys.readouterr().out
    assert "Pruebas de infraestructura, sin requisito (infra: 1):" in out
    assert "    tests/test_a.py (1): SPA" in out


# --- Frontend -------------------------------------------------------------------

FRONTEND_SUITE = """\
import { describe, expect, it, test } from "vitest";

// it("comentado sin marcador", () => {});
/* test("en un bloque", () => {}); */
const re = /\\(it\\("no es una prueba"/;
const texto = "it('tampoco')";

describe("BaseButton", () => {
  it("con requisito req('RNF-10')", () => {
    expect(re.test("(")).toBe(true);
  });

  it("sin marcador (con paréntesis en el título)", async () => {
    expect(texto).toBe(`it("${texto}")`);
  });

  it.each([
    ["a", 1],
    ["b", 2],
  ])(
    "%s de infraestructura infra('tabla de casos')",
    (letra, n) => {},
  );

  it.skipIf(process.env.CI)("condicional sin marcador", () => {});
  it.todo("pendiente, sin cuerpo");
  test.skip(`plantilla con req('RN-01')`, () => {});
  vi.fn().test("método, no prueba");
});

describe("Documentos infra('heredado del describe')", () => {
  it("hereda infra", () => {});
  it("con req a la vez req('RN-01')", () => {});
});

describe("Contenedor req('RF-IN-01')", () => {
  test.beforeEach(() => {});
  test("hereda req", () => {});
});
"""


def test_el_frontend_distingue_pruebas_con_y_sin_marcador() -> None:
    scan = tr.scan_frontend_source(FRONTEND_SUITE, "frontend/src/x.test.ts")

    assert scan.untagged == ["frontend/src/x.test.ts:13", "frontend/src/x.test.ts:25"]
    assert scan.infra == [
        tr.InfraUse("frontend/src/x.test.ts:21", "tabla de casos"),
        tr.InfraUse("frontend/src/x.test.ts:32", "heredado del describe"),
    ]
    assert scan.errors == ["frontend/src/x.test.ts:33: lleva req e infra a la vez"]
    assert {(m.kind, m.value, m.test) for m in scan.markers} == {
        ("req", "RNF-10", "frontend/src/x.test.ts:9"),
        ("req", "RN-01", "frontend/src/x.test.ts:27"),
        ("req", "RN-01", "frontend/src/x.test.ts:33"),
        ("req", "RF-IN-01", "frontend/src/x.test.ts:36"),
    }


def test_el_frontend_lee_las_anotaciones_de_playwright() -> None:
    source = (
        "test.describe('chat', () => {\n"
        "  test('accesible', { annotation: { type: 'infra', description: 'humo' } },"
        " async ({ page }) => {});\n"
        "  test.beforeEach(async ({ page }) => {});\n"
        "  test('sin nada', async () => { test.skip(); });\n"
        "});\n"
    )

    scan = tr.scan_frontend_source(source, "frontend/e2e/chat.spec.ts")

    assert scan.infra == [tr.InfraUse("frontend/e2e/chat.spec.ts:2", "humo")]
    assert scan.untagged == ["frontend/e2e/chat.spec.ts:4"]
    assert scan.markers == []


@pytest.mark.parametrize(
    "title",
    ["sin comillas req(RF-IN-01)", "motivo vacío infra('')", "sin comillas owasp(A01)"],
)
def test_un_marcador_mal_escrito_en_el_titulo_es_un_error(title: str) -> None:
    scan = tr.scan_frontend_source(f'it("{title}", () => {{}});\n', "frontend/src/x.test.ts")

    assert len(scan.errors) == 1
    assert scan.errors[0].startswith("frontend/src/x.test.ts:1: ")


def test_check_falla_si_una_prueba_del_frontend_no_lleva_marcador(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = _write_suite(tmp_path, {})
    (tmp_path / "frontend" / "src").mkdir(parents=True)
    (tmp_path / "frontend" / "src" / "a.test.ts").write_text(
        'it("traza req(\'RN-01\')", () => {});\nit("no traza", () => {});\n', encoding="utf-8"
    )

    assert tr.main([*args, "--check"]) == 1
    out = capsys.readouterr().out
    assert "    frontend/src/a.test.ts:2" in out


def test_las_pruebas_reales_del_frontend_se_reconocen_todas() -> None:
    """Cada it() y test() del frontend real cuenta como prueba, trazada o no."""
    frontend = tr.DEFAULT_FRONTEND
    if not (frontend / "src").is_dir():
        pytest.skip("sin frontend en esta copia")
    calls = re.compile(r"^\s*(?:it|test)(?:\.(?:only|skip|each|concurrent))?\(", re.MULTILINE)
    expected = sum(
        len(calls.findall(path.read_text(encoding="utf-8")))
        for pattern in ("src/**/*.test.ts", "e2e/**/*.spec.ts")
        for path in frontend.glob(pattern)
    )

    scan = tr.scan_frontend(tr.DEFAULT_FRONTEND)

    assert scan.errors == []
    traced = {m.test for m in scan.markers if m.kind == "req"}
    assert len(scan.untagged) + len(scan.infra) + len(traced) == expected


# --- Cobertura parcial declarada ------------------------------------------------


def test_la_cobertura_parcial_declarada_sale_en_el_informe(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tr, "PARTIAL_COVERAGE", {"RF-CO-01": "faltan las herramientas"})
    args = _write_suite(
        tmp_path,
        {
            "test_a.py": (
                'import pytest\n\n@pytest.mark.req("RF-IN-01", "RF-CO-01", "RN-01", "RN-F-01", '
                f'"RNF-01")\n@pytest.mark.owasp({ALL_OWASP})\ndef test_a() -> None: ...\n'
            )
        },
    )

    assert tr.main([*args, "--check", "--strict"]) == 0
    out = capsys.readouterr().out
    assert "Cobertura parcial declarada, que --strict no ve (1):" in out
    assert "    RF-CO-01  faltan las herramientas" in out

    assert tr.main([*args, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["partial"] == {"RF-CO-01": "faltan las herramientas"}


def test_la_cobertura_parcial_de_un_id_inexistente_es_un_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tr, "PARTIAL_COVERAGE", {"RF-ZZ-09": "no existe"})
    args = _write_suite(
        tmp_path,
        {"test_a.py": 'import pytest\n\n@pytest.mark.req("RN-01")\ndef test_a() -> None: ...\n'},
    )

    assert tr.main([*args, "--check"]) == 1


def test_la_cobertura_parcial_real_cita_requisitos_de_la_especificacion() -> None:
    spec = tr.parse_spec(tr.DEFAULT_SPEC.read_text(encoding="utf-8"))

    assert set(REAL_PARTIAL) == {"RF-CO-01", "RF-CF-04", "RF-MO-02", "RNF-10"}
    assert set(REAL_PARTIAL) <= set(spec.requirements)
    assert all(reason.strip() for reason in REAL_PARTIAL.values())


# --- Categorías OWASP cubiertas por etapas de CI ----------------------------------

CI_YML = """\
name: CI

on:
  pull_request:

jobs:  # los ids son las claves de este nivel
  # ---------------------------------------------- lint
  lint-backend:
    name: lint · backend
    runs-on: ubuntu-latest
    steps:
      - name: ruff
        run: |
          echo "falso:"
          uv run ruff check
  "seguridad":
    name: Seguridad visible
    needs: [lint-backend]
    steps:
      - run: pip-audit

  imagen: {runs-on: ubuntu-latest}

env:
  fuera-de-jobs: "1"
"""

# Todas las categorías OWASP con prueba salvo A03.
SIN_A03 = ", ".join(f'"{c}"' for c in tr.OWASP_CATEGORIES if c != "A03")
TODO_SALVO_A03 = {
    "test_a.py": (
        "import pytest\n\n"
        '@pytest.mark.req("RF-IN-01", "RF-CO-01", "RN-01", "RN-F-01", "RNF-01")\n'
        f"@pytest.mark.owasp({SIN_A03})\ndef test_a() -> None: ...\n"
    )
}


def _write_ci(tmp_path: Path, text: str = CI_YML) -> list[str]:
    """Escribe un ``ci.yml`` de ejemplo y devuelve el argumento ``--ci`` de la CLI."""
    path = tmp_path / ".github" / "workflows" / "ci.yml"
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    return ["--ci", str(path)]


def test_lee_los_ids_de_los_jobs_y_no_su_name() -> None:
    assert tr.parse_ci_jobs(CI_YML) == ("lint-backend", "seguridad", "imagen")


def test_sin_clave_jobs_no_hay_jobs() -> None:
    assert tr.parse_ci_jobs("name: CI\non:\n  push:\n") == ()
    assert tr.parse_ci_jobs("name: CI\njobs: {a: {runs-on: x}}\n") == ()


def test_lee_los_jobs_del_ci_yml_real() -> None:
    jobs = tr.parse_ci_jobs(tr.DEFAULT_CI.read_text(encoding="utf-8"))

    assert set(jobs) == {
        "lint-backend",
        "lint-frontend",
        "lint-plataforma",
        "seguridad",
        "pruebas-backend",
        "cobertura-backend",
        "frontend",
        "imagen",
        "ci",
    }


def test_strict_acepta_una_categoria_cubierta_por_un_job_que_existe(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    args = [*_write_suite(tmp_path, TODO_SALVO_A03), *_write_ci(tmp_path)]

    assert tr.main([*args, "--check", "--strict"]) == 1
    assert "1 categorías OWASP sin prueba ni etapa de CI" in capsys.readouterr().out

    monkeypatch.setattr(
        tr,
        "CI_COVERAGE",
        (
            tr.CiCoverage("A03", "seguridad", "pip-audit y gitleaks", "falta el SBOM"),
            tr.CiCoverage("A03", "imagen", "Trivy sobre la imagen"),
        ),
    )

    assert tr.main([*args, "--check", "--strict"]) == 0
    out = capsys.readouterr().out
    assert "Cubiertas por etapas de CI, que --strict acepta porque su job existe" in out
    assert "(1):\n    A03    seguridad: pip-audit y gitleaks\n" in out
    assert "           falta: falta el SBOM\n           imagen: Trivy sobre la imagen" in out
    assert "Sin prueba ni etapa de CI" not in out

    assert tr.main([*args, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["owasp_ci"][0] == {
        "category": "A03",
        "job": "seguridad",
        "stages": "pip-audit y gitleaks",
        "missing": "falta el SBOM",
    }
    assert "A03" not in data["owasp_covered"]
    assert data["owasp_uncovered"] == []


def test_un_job_inexistente_hace_fallar_check_y_no_cubre_la_categoria(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # «Seguridad visible» es el name del job, no su id.
    monkeypatch.setattr(
        tr, "CI_COVERAGE", (tr.CiCoverage("A03", "Seguridad visible", "pip-audit"),)
    )
    args = [*_write_suite(tmp_path, TODO_SALVO_A03), *_write_ci(tmp_path)]

    assert tr.main([*args, "--check"]) == 1
    out = capsys.readouterr().out
    assert "Cobertura por CI de A03 con el job Seguridad visible: el job no existe en" in out
    assert "Cubiertas por etapas de CI, que --strict acepta porque su job existe" in out
    assert "(0):" in out

    assert tr.main([*args, "--json", "--check", "--strict"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["owasp_ci"] == []
    assert data["owasp_uncovered"] == ["A03"]


@pytest.mark.parametrize(
    ("entry", "reason"),
    [
        (("A11", "seguridad", "pip-audit"), "no es una categoría OWASP 2025"),
        (("LLM00", "imagen", "Trivy"), "no es una categoría OWASP 2025"),
        (("A03", "seguridad", "  "), "no dice qué etapas la cubren"),
    ],
)
def test_una_entrada_de_ci_mal_declarada_hace_fallar_check(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    entry: tuple[str, str, str],
    reason: str,
) -> None:
    monkeypatch.setattr(tr, "CI_COVERAGE", (tr.CiCoverage(*entry),))
    args = [*_write_suite(tmp_path, TODO_SALVO_A03), *_write_ci(tmp_path)]

    assert tr.main([*args, "--check"]) == 1
    assert reason in capsys.readouterr().out


def test_sin_ci_yml_ninguna_entrada_vale_y_check_falla(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    args = [*_write_suite(tmp_path, TODO_SALVO_A03), "--ci", str(tmp_path / "no-existe.yml")]

    assert tr.main([*args, "--check"]) == 0  # sin entradas, el fichero no hace falta

    monkeypatch.setattr(tr, "CI_COVERAGE", (tr.CiCoverage("A03", "seguridad", "pip-audit"),))

    assert tr.main([*args, "--check"]) == 1
    assert "no se reconoce ninguna cobertura por etapas de CI" in capsys.readouterr().out


def test_la_cobertura_por_ci_real_cita_jobs_y_categorias_que_existen() -> None:
    jobs = tr.parse_ci_jobs(tr.DEFAULT_CI.read_text(encoding="utf-8"))
    spec = tr.parse_spec(tr.DEFAULT_SPEC.read_text(encoding="utf-8"))

    report = tr.build_report(spec, tr.Scan(), "spec", ci=REAL_CI, ci_jobs=jobs)

    assert report.errors == []
    assert report.owasp_ci == sorted(REAL_CI, key=lambda e: tr.OWASP_CATEGORIES.index(e.category))
    assert {e.category for e in REAL_CI} == {"A02", "A03", "A06"}
    # A03 la cubre CI entera, salvo el SBOM; A02 y A06, en parte: dicen qué falta.
    assert {e.category for e in REAL_CI if e.missing} == {"A02", "A03", "A06"}
    assert all(e.stages.strip() for e in REAL_CI)
