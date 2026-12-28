"""Matriz de trazabilidad entre la especificación y las pruebas de Kapataz.

Lee los identificadores de ``docs/01-especificacion.md`` y los cruza con los
marcadores de las pruebas. Solo usa la biblioteca estándar y no importa las
pruebas: las analiza con ``ast`` (backend) o con un analizador léxico mínimo
de JavaScript (frontend).

Uso, desde ``backend/``::

    uv run python tools/traceability.py                   # matriz breve
    uv run python tools/traceability.py --check           # falla si hay IDs inexistentes
    uv run python tools/traceability.py --check --strict  # falla también si falta alguna prueba
    uv run python tools/traceability.py --json            # resultado en JSON

Identificadores de la especificación
    Filas de tabla que empiezan por ``| HU-NN |``, ``| RF-XX-NN |``,
    ``| RN-NN |``, ``| RN-F-NN |`` o ``| RNF-NN |``. Las historias de usuario
    (HU) no llevan marcador de prueba: se verifican a través de sus RF, RN y
    escenarios (§2 de la especificación). Se informan aparte, no cuentan como
    requisitos sin prueba y citarlas en un marcador es un error.

Marcadores del backend (``backend/tests/**/*.py``)
    ``@pytest.mark.req("ID")``, con uno o varios identificadores, en una
    función, en una clase, en ``pytestmark`` de módulo o de clase, o en
    ``pytest.param(..., marks=...)``. También vale ``mark.req`` si se importa
    ``from pytest import mark``. El argumento tiene que ser una cadena literal.
    ``@pytest.mark.owasp("A01")`` o ``("LLM01")`` traza las categorías del
    OWASP Top 10 web y del OWASP Top 10 para LLM, edición 2025 (ADR-021).
    ``@pytest.mark.infra("motivo")`` marca una prueba de infraestructura sin
    requisito propio (adaptadores y dobles, herramientas, SPA, health,
    OpenAPI, migraciones...; Borja, 30/11/2026). Lleva un único argumento, el
    motivo, como cadena literal no vacía. Se lista aparte y no cubre ningún
    requisito. Una prueba no puede llevar a la vez ``req`` e ``infra``, ni
    propios ni heredados de su clase o de su módulo.

Marcadores del frontend (``frontend/``, Vitest y Playwright)
    Convención: ``req('ID')``, ``owasp('A01')`` o ``infra('motivo')`` al final
    del título de la prueba, por ejemplo
    ``it("envía el mensaje req('RF-CO-01')", ...)``, o una anotación de
    Playwright ``{ type: 'req', description: 'RF-CO-01' }`` antes de la
    función de la prueba. Se leen los ficheros ``*.spec.*`` y ``*.test.*`` con
    extensión js o ts, sin entrar en ``node_modules`` ni ``dist``. Si
    ``frontend/`` no existe, se ignora.

    Una prueba es una llamada a ``it`` o ``test`` (también con ``.only``,
    ``.skip``, ``.each(...)``, ``.skipIf(...)``...) cuyo primer argumento es
    una cadena literal; ``it.todo`` no cuenta. Hereda los marcadores del
    título de los ``describe`` (o ``test.describe``) que la contienen. Una
    llamada cuyo título no es una cadena literal no se reconoce como prueba.

Qué hace fallar ``--check`` (código de salida 1)
    - Una prueba cita un ID que no existe en la especificación o una HU.
    - Una prueba cita una categoría OWASP que no existe. ADR-021 pide que esto
      falle desde el Bloque 1: es el mismo error de escritura que un ID
      inexistente.
    - Una prueba, del backend o del frontend, sin marcador ``req`` ni
      ``infra``, o con los dos a la vez.
    - Un marcador sin argumento literal, un ``infra`` sin motivo, un fichero de
      prueba que no se puede analizar, un ID repetido en la especificación o
      un ID de ``PARTIAL_COVERAGE`` que no existe en ella.
    - Una entrada de ``CI_COVERAGE`` que cita una categoría OWASP inexistente,
      un job que no existe en ``.github/workflows/ci.yml`` o que no dice qué
      etapas la cubren, o un ``ci.yml`` que no se puede leer cuando la lista
      tiene entradas.

Qué solo hace fallar ``--check --strict``
    - Requisitos (RF, RN, RNF) sin prueba.
    - Categorías OWASP sin prueba ni entrada válida en ``CI_COVERAGE``
      (ADR-021).

    En el Bloque 1 casi todos los requisitos están sin prueba, así que la CI
    usa ``--check``. El plan de verificación (Parte II) exige ``--strict``:
    ningún requisito ni categoría OWASP sin prueba.

Cobertura parcial declarada
    ``--strict`` solo ve si un requisito tiene alguna prueba, no si la tiene
    entera. ``PARTIAL_COVERAGE`` declara los requisitos que se sabe que solo
    están cubiertos en parte, con lo que falta, y el informe los lista aparte.
    Cuando el bloque que los completa llega, se quitan de la lista.

Categorías OWASP cubiertas por etapas de CI
    Algunas categorías las cubren etapas de CI y no una prueba con marcador:
    A03 entera y A02 y A06 en parte (ADR-021; Borja, 01/12/2026).
    ``CI_COVERAGE`` las declara: cada entrada lleva la categoría, el id del job
    en ``ci.yml`` (la clave bajo ``jobs:``, no su ``name``), las etapas que la
    cubren y, si la cobertura es parcial, qué falta. El informe las lista
    aparte. ``--strict`` da una categoría por cubierta con esta lista solo si
    su job existe en ``ci.yml``; los ids se leen con un análisis mínimo del
    YAML, sin PyYAML (``--ci`` cambia el fichero).

Sin ``--check`` el código de salida es siempre 0. Un error de uso o una
especificación que no se puede leer devuelven 2.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
import textwrap
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
DEFAULT_SPEC: Final = REPO_ROOT / "docs" / "01-especificacion.md"
DEFAULT_TESTS: Final = REPO_ROOT / "backend" / "tests"
DEFAULT_FRONTEND: Final = REPO_ROOT / "frontend"
DEFAULT_CI: Final = REPO_ROOT / ".github" / "workflows" / "ci.yml"

SPEC_ROW_RE: Final = re.compile(
    r"^\|\s*(HU-\d{2}|RF-[A-Z]{2}-\d{2}|RN-F-\d{2}|RN-\d{2}|RNF-\d{2})\s*\|"
)
OWASP_CATEGORIES: Final[tuple[str, ...]] = tuple(f"A{n:02d}" for n in range(1, 11)) + tuple(
    f"LLM{n:02d}" for n in range(1, 11)
)
TRACE_KINDS: Final = frozenset({"req", "owasp"})
MARKER_KINDS: Final = TRACE_KINDS | {"infra"}
FAMILIES: Final = ("RF", "RN", "RNF")

# Requisitos con prueba que se sabe que solo están cubiertos en parte. --strict
# no lo ve: le basta una prueba para darlos por cubiertos. Cada entrada se quita
# cuando llega el bloque que completa su requisito.
PARTIAL_COVERAGE: Final[Mapping[str, str]] = {
    "RF-MO-02": (
        "entrar, chat, presupuesto y factura, con emulación de móvil; la voz, la "
        "importación de PDF, la foto y las demás pantallas llegan en el Bloque 11"
    ),
    "RF-AC-02": (
        "solo cerrar la sesión de este dispositivo; ver las demás y cerrarlas llega "
        "en la fase 4 del Bloque 10"
    ),
    "RF-CO-01": (
        "solo el chat con FakeLlm; las herramientas del agente que consultan la base "
        "de datos llegan en el Bloque 6"
    ),
    "RF-CF-04": (
        "solo la regla del espacio de demostración (seed_demo y RLS); el botón, la "
        "entrada en el espacio y el vaciado llegan en su bloque"
    ),
    "RNF-10": (
        "solo roles, etiquetas y foco en pruebas de componentes; los contrastes "
        "automáticos llegan en el Bloque 10"
    ),
}


@dataclass(frozen=True)
class CiCoverage:
    """Una categoría OWASP cubierta, entera o en parte, por etapas de un job de CI.

    ``job`` es el id del job en ``.github/workflows/ci.yml`` (la clave bajo
    ``jobs:``), no su ``name`` visible. ``missing`` dice qué falta si la
    cobertura de la categoría es parcial; va vacío si no falta nada o si lo que
    falta ya se anota en otra entrada de la misma categoría.
    """

    category: str
    job: str
    stages: str
    missing: str = ""


# Categorías OWASP que cubren etapas de CI y no una prueba con marcador (ADR-021,
# «Categorías cubiertas por etapas de CI»; Borja, 01/12/2026). --strict las da por
# cubiertas solo si su job existe en ci.yml. Una entrada se quita o se cambia en
# el mismo PR que cambia su etapa en ci.yml.
CI_COVERAGE: Final[Sequence[CiCoverage]] = (
    CiCoverage(
        "A02",
        "seguridad",
        "Trivy misconfig sobre el Dockerfile (no analiza Compose); "
        "Semgrep con p/dockerfile y p/github-actions",
        "ZAP baseline contra la app servida (plan de verificación, Fase 7)",
    ),
    CiCoverage(
        "A02",
        "imagen",
        "«Sin root» y «Contenedores en marcha sin credenciales del propietario» (ADR-024), "
        "con kapataz-voz conectado como kapataz_voice y sin secretos que no necesita "
        "(D1 y S9-01 del Bloque 9)",
    ),
    CiCoverage(
        "A02",
        "lint-plataforma",
        "kapataz_owner solo en kapataz-db y kapataz-migrate (ADR-024); kapataz-voz solo "
        "con lo que necesita, la URL de kapataz_voice, sin salida y con el tmpfs del audio "
        "que solo comparte con la api (D1, D3 y S9-01 del Bloque 9)",
    ),
    CiCoverage(
        "A03",
        "seguridad",
        "pip-audit, npm audit (--audit-level=high), Trivy sobre el repositorio "
        "(vulnerabilidades y secretos) y gitleaks",
        "SBOM: el job sbom-y-auditoria que cita el plan no existe todavía",
    ),
    CiCoverage("A03", "imagen", "Trivy sobre la imagen"),
    CiCoverage(
        "A03",
        "lint-plataforma",
        "acciones fijadas por SHA, imágenes por digest y nunca latest (ADR-022)",
    ),
    CiCoverage(
        "A03",
        "lint-backend",
        "uv sync --locked: dependencias de Python con la huella del lock, como en "
        "todos los jobs de Python",
    ),
    CiCoverage(
        "A03",
        "lint-frontend",
        "npm ci: dependencias de Node con la huella del lock, como en todos los jobs de Node",
    ),
    CiCoverage(
        "A06",
        "lint-backend",
        "contratos de import-linter: capas, el SDK de Anthropic solo en "
        "infrastructure.llm, SanitizedPrompt solo desde el seudonimizador, la API "
        "sin persistencia, fastembed solo en infrastructure.embeddings, pgvector "
        "solo en infrastructure.persistence, faster-whisper solo en "
        "infrastructure.speech y nadie importa ctranslate2 ni PyAV",
        "los escenarios Gherkin del plan de verificación (Parte II)",
    ),
    CiCoverage(
        "A06",
        "seguridad",
        "regla propia de Semgrep contra float en domain/billing, con sus casos",
    ),
)

PYTEST_FILE_RE: Final = re.compile(r"^(test_.*|.*_test)\.py$")
FRONTEND_TEST_RE: Final = re.compile(r"\.(spec|test)\.[cm]?[jt]sx?$")
FRONTEND_SKIP_DIRS: Final = frozenset({"node_modules", "dist", ".git", "coverage"})
FRONTEND_INLINE_RE: Final = re.compile(r"""\b(req|owasp|infra)\(\s*["'`]([^"'`]*)["'`]\s*\)""")
FRONTEND_ANNOTATION_RE: Final = re.compile(
    r"""\btype\s*:\s*["'`](req|owasp|infra)["'`]\s*,\s*description\s*:\s*["'`]([^"'`]*)["'`]"""
)


def family(req_id: str) -> str:
    """Devuelve la familia de un identificador: HU, RF, RN (incluye RN-F) o RNF."""
    for prefix in ("HU", "RNF", "RF", "RN"):
        if req_id.startswith(f"{prefix}-"):
            return prefix
    msg = f"Identificador desconocido: {req_id}"
    raise ValueError(msg)


# --- Especificación -----------------------------------------------------------


@dataclass(frozen=True)
class Spec:
    """Identificadores de la especificación, en orden de aparición."""

    requirements: tuple[str, ...]
    user_stories: tuple[str, ...]
    duplicates: tuple[str, ...] = ()


def parse_spec(text: str) -> Spec:
    """Extrae los identificadores de las filas de tabla de la especificación."""
    seen: set[str] = set()
    requirements: list[str] = []
    user_stories: list[str] = []
    duplicates: list[str] = []
    for line in text.splitlines():
        match = SPEC_ROW_RE.match(line)
        if match is None:
            continue
        req_id = match.group(1)
        if req_id in seen:
            duplicates.append(req_id)
            continue
        seen.add(req_id)
        (user_stories if req_id.startswith("HU-") else requirements).append(req_id)
    return Spec(tuple(requirements), tuple(user_stories), tuple(duplicates))


# --- Jobs de CI ---------------------------------------------------------------

# Una clave de primer nivel del YAML: «jobs:», con un comentario detrás o sin él.
_CI_JOBS_RE: Final = re.compile(r"^jobs\s*:\s*(?:#.*)?$")
# Una clave de mapa, con comillas o sin ellas. GitHub exige que el id de un job
# empiece por letra o «_» y siga con letras, cifras, «-» o «_».
_CI_KEY_RE: Final = re.compile(r"""^(["']?)([A-Za-z_][A-Za-z0-9_-]*)\1\s*:(?:\s|$)""")


def parse_ci_jobs(text: str) -> tuple[str, ...]:
    """Ids de los jobs de un workflow de GitHub Actions, sin PyYAML.

    Análisis mínimo, suficiente para ``ci.yml``: busca la clave ``jobs:`` en la
    columna 0 y toma las claves de su primer nivel de sangría. Las líneas en
    blanco y los comentarios no cuentan. Los mapas en una línea
    (``jobs: {a: ...}``) no se reconocen: con ellos no sale ningún job.
    """
    jobs: list[str] = []
    in_jobs = False
    job_indent: int | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent == 0:
            in_jobs = _CI_JOBS_RE.match(line) is not None
            continue
        if not in_jobs:
            continue
        if job_indent is None:
            job_indent = indent
        if indent == job_indent:
            match = _CI_KEY_RE.match(stripped)
            if match is not None:
                jobs.append(match.group(2))
    return tuple(jobs)


# --- Pruebas ------------------------------------------------------------------


@dataclass(frozen=True)
class MarkerUse:
    """Un identificador citado por un marcador ``req`` u ``owasp``."""

    kind: str
    value: str
    test: str


@dataclass(frozen=True)
class InfraUse:
    """Una prueba de infraestructura (``infra``) y su motivo."""

    test: str
    reason: str


@dataclass
class Scan:
    """Marcadores encontrados en las pruebas y problemas al leerlas."""

    markers: list[MarkerUse] = field(default_factory=list)
    untagged: list[str] = field(default_factory=list)
    infra: list[InfraUse] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def extend(self, other: Scan) -> None:
        self.markers.extend(other.markers)
        self.untagged.extend(other.untagged)
        self.infra.extend(other.infra)
        self.errors.extend(other.errors)


@dataclass(frozen=True)
class _Tags:
    """Lo que dicen los marcadores de un nodo: si hay ``req`` y los motivos ``infra``."""

    has_req: bool = False
    infra: tuple[str, ...] = ()

    def inherit(self, outer: _Tags) -> _Tags:
        return _Tags(self.has_req or outer.has_req, (*outer.infra, *self.infra))


def _classify(scan: Scan, test: str, tags: _Tags) -> None:
    """Anota una prueba como trazada, de infraestructura, sin marcador o mal marcada."""
    if tags.has_req and tags.infra:
        scan.errors.append(f"{test}: lleva req e infra a la vez")
    elif tags.infra:
        scan.infra.append(InfraUse(test, "; ".join(tags.infra)))
    elif not tags.has_req:
        scan.untagged.append(test)


def _mark_kind(func: ast.expr) -> str | None:
    """Devuelve ``req``, ``owasp`` o ``infra`` si ``func`` es ``pytest.mark.X`` o ``mark.X``."""
    if not isinstance(func, ast.Attribute) or func.attr not in MARKER_KINDS:
        return None
    base = func.value
    if (isinstance(base, ast.Name) and base.id == "mark") or (
        isinstance(base, ast.Attribute) and base.attr == "mark"
    ):
        return func.attr
    return None


def _pytestmark_values(body: Sequence[ast.stmt]) -> list[ast.expr]:
    values: list[ast.expr] = []
    for stmt in body:
        if isinstance(stmt, ast.Assign):
            if any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in stmt.targets):
                values.append(stmt.value)
        elif isinstance(stmt, ast.AnnAssign | ast.AugAssign):
            target = stmt.target
            if isinstance(target, ast.Name) and target.id == "pytestmark" and stmt.value:
                values.append(stmt.value)
    return values


def _infra_reason(call: ast.Call) -> str | None:
    """El motivo de ``infra("motivo")``, o ``None`` si no es una única cadena no vacía."""
    if len(call.args) != 1 or call.keywords:
        return None
    arg = call.args[0]
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value.strip():
        return arg.value.strip()
    return None


class _PythonCollector:
    def __init__(self, rel: str, *, collect_tests: bool) -> None:
        self.rel = rel
        self.collect_tests = collect_tests
        self.scan = Scan()

    def marks_in(self, nodes: Iterable[ast.AST], test: str) -> _Tags:
        """Registra los marcadores de ``nodes`` y dice si hay ``req`` y qué ``infra``."""
        has_req = False
        infra: list[str] = []
        for node in nodes:
            for sub in ast.walk(node):
                if not isinstance(sub, ast.Call):
                    continue
                kind = _mark_kind(sub.func)
                if kind is None:
                    continue
                if kind == "infra":
                    reason = _infra_reason(sub)
                    if reason is None:
                        self.scan.errors.append(
                            f"{self.rel}:{sub.lineno}: infra() necesita un único argumento, "
                            "el motivo, como cadena literal no vacía"
                        )
                    else:
                        infra.append(reason)
                    continue
                if not sub.args or sub.keywords:
                    self.scan.errors.append(
                        f"{self.rel}:{sub.lineno}: {kind}() necesita los identificadores "
                        "como argumentos posicionales"
                    )
                for arg in sub.args:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        self.scan.markers.append(MarkerUse(kind, arg.value, test))
                        has_req = has_req or kind == "req"
                    else:
                        self.scan.errors.append(
                            f"{self.rel}:{arg.lineno}: {kind}() con un argumento que no "
                            "es una cadena literal"
                        )
        return _Tags(has_req, tuple(infra))

    def visit_body(
        self, body: Sequence[ast.stmt], prefix: str, *, inherited: _Tags, in_tests: bool
    ) -> None:
        for stmt in body:
            if isinstance(stmt, ast.ClassDef):
                name = f"{prefix}::{stmt.name}"
                tags = self.marks_in([*stmt.decorator_list, *_pytestmark_values(stmt.body)], name)
                self.visit_body(
                    stmt.body,
                    name,
                    inherited=tags.inherit(inherited),
                    in_tests=in_tests and stmt.name.startswith("Test"),
                )
            elif isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
                name = f"{prefix}::{stmt.name}"
                tags = self.marks_in(stmt.decorator_list, name)
                if in_tests and self.collect_tests and stmt.name.startswith("test"):
                    _classify(self.scan, name, tags.inherit(inherited))


def scan_python_source(source: str, rel: str, *, collect_tests: bool = True) -> Scan:
    """Analiza el código de un fichero de pruebas sin importarlo."""
    try:
        tree = ast.parse(source, filename=rel)
    except SyntaxError as exc:
        return Scan(errors=[f"{rel}:{exc.lineno}: no se puede analizar: {exc.msg}"])
    collector = _PythonCollector(rel, collect_tests=collect_tests)
    module_tags = collector.marks_in(_pytestmark_values(tree.body), rel)
    collector.visit_body(tree.body, rel, inherited=module_tags, in_tests=True)
    return collector.scan


def _read(path: Path, rel: str, scan: Scan) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        scan.errors.append(f"{rel}: no se puede leer: {exc}")
        return None


def scan_backend(tests_dir: Path) -> Scan:
    """Recorre ``tests_dir`` y analiza cada ``*.py``. Si no existe, no hay pruebas."""
    scan = Scan()
    if not tests_dir.is_dir():
        return scan
    base = tests_dir.parent
    for path in sorted(tests_dir.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(base).as_posix()
        source = _read(path, rel, scan)
        if source is not None:
            collect = PYTEST_FILE_RE.match(path.name) is not None
            scan.extend(scan_python_source(source, rel, collect_tests=collect))
    return scan


# --- Frontend -----------------------------------------------------------------

# Tras estos signos o palabras, «/» abre una expresión regular y no es una división.
_REGEX_AFTER_PUNCT: Final = frozenset("(,=:[!&|?{};+-*%<>~^")
_REGEX_AFTER_WORDS: Final = frozenset(
    {
        "await",
        "case",
        "delete",
        "do",
        "else",
        "in",
        "instanceof",
        "new",
        "of",
        "return",
        "throw",
        "typeof",
        "void",
        "yield",
    }
)
_WORD_RE: Final = re.compile(r"[A-Za-z0-9_$]+")
# Una llamada a describe, it o test, con su cadena de modificadores (.only, .each...).
_JS_CALL_RE: Final = re.compile(
    r"(?<![\w$.])(describe|it|test)((?:\s*\.\s*[A-Za-z_$][\w$]*)*)\s*\("
)
# req(RF-IN-01) sin comillas: la herramienta no lo lee, así que es un error.
_UNQUOTED_MARKER_RE: Final = re.compile(r"""\b(?:req|owasp|infra)\((?!\s*["'`])""")
_JS_CHAIN_RE: Final = re.compile(r"((?:\s*\.\s*[A-Za-z_$][\w$]*)*)\s*\(")
_JS_BODY_RE: Final = re.compile(r"=>|\bfunction\b|\basync\b")
# Modificadores que reciben su propia lista de argumentos antes de la del título.
_JS_TABLE_MODIFIERS: Final = frozenset({"each", "for", "skipIf", "runIf"})
# test.X(...) e it.X(...) que no declaran una prueba (Vitest y Playwright).
_JS_NOT_A_TEST: Final = frozenset(
    {
        "afterAll",
        "afterEach",
        "beforeAll",
        "beforeEach",
        "extend",
        "info",
        "setTimeout",
        "slow",
        "step",
        "todo",
        "use",
    }
)


@dataclass(frozen=True)
class _MaskedJs:
    """Código JavaScript con comentarios, cadenas y expresiones regulares en blanco.

    Conserva las posiciones y los saltos de línea. Las comillas de cada cadena
    se quedan en su sitio, y ``literals`` lleva de la que abre a la que cierra.
    """

    text: str
    literals: dict[int, int]


class _JsMasker:
    """Autómata que enmascara un fichero de JavaScript o TypeScript.

    No es un analizador completo: le basta con no confundir los paréntesis de
    las cadenas, las plantillas, los comentarios y las expresiones regulares
    con los del código.
    """

    def __init__(self, source: str) -> None:
        self.source = source
        self.out = list(source)
        self.literals: dict[int, int] = {}
        # Llaves abiertas en el código de fuera y en cada ${...}, y comillas de las
        # plantillas abiertas.
        self.braces: list[int] = [0]
        self.templates: list[int] = []
        self.in_template = False
        self.last = ""  # último signo o palabra del código, para distinguir «/»

    def blank(self, start: int, end: int) -> None:
        for k in range(start, min(end, len(self.source))):
            if self.out[k] != "\n":
                self.out[k] = " "

    def run(self) -> _MaskedJs:
        i = 0
        while i < len(self.source):
            i = self.template_step(i) if self.in_template else self.code_step(i)
        return _MaskedJs("".join(self.out), self.literals)

    def template_step(self, i: int) -> int:
        char = self.source[i]
        if char == "\\":
            self.blank(i, i + 2)
            return i + 2
        if char == "`":
            self.literals[self.templates.pop()] = i
            self.in_template = False
            self.last = "`"
            return i + 1
        if self.source.startswith("${", i):
            self.braces.append(0)
            self.in_template = False
            self.last = "{"
            return i + 2
        self.blank(i, i + 1)
        return i + 1

    def code_step(self, i: int) -> int:
        source = self.source
        char = source[i]
        if source.startswith(("//", "/*"), i):
            return self.comment(i)
        if char in "'\"":
            return self.string(i, char)
        if char == "`":
            self.templates.append(i)
            self.in_template = True
            return i + 1
        if char == "/" and (
            not self.last or self.last in _REGEX_AFTER_PUNCT or self.last in _REGEX_AFTER_WORDS
        ):
            return self.regex(i)
        if char == "}" and self.braces[-1] == 0 and len(self.braces) > 1:
            self.braces.pop()  # fin de ${...}: se vuelve a la plantilla
            self.in_template = True
            return i + 1
        self.braces[-1] += {"{": 1, "}": -1}.get(char, 0)
        word = _WORD_RE.match(source, i)
        end = i + 1 if word is None else word.end()
        if not char.isspace():
            self.last = source[i:end]
        return end

    def comment(self, i: int) -> int:
        source = self.source
        if source.startswith("//", i):
            end = source.find("\n", i)
            end = len(source) if end == -1 else end
        else:
            end = source.find("*/", i + 2)
            end = len(source) if end == -1 else end + 2
        self.blank(i, end)
        return end

    def string(self, i: int, quote: str) -> int:
        source = self.source
        j = i + 1
        while j < len(source) and source[j] not in (quote, "\n"):
            j += 2 if source[j] == "\\" else 1
        if j < len(source) and source[j] == quote:
            self.literals[i] = j
        self.blank(i + 1, j)
        self.last = quote
        return j + 1

    def regex(self, i: int) -> int:
        source = self.source
        j = i + 1
        in_class = False
        while j < len(source) and source[j] != "\n":
            if source[j] == "\\":
                j += 2
                continue
            if source[j] == "[":
                in_class = True
            elif source[j] == "]":
                in_class = False
            elif source[j] == "/" and not in_class:
                break
            j += 1
        self.blank(i + 1, j)
        self.last = ")"  # tras una expresión regular, «/» es una división
        return j + 1


def _closing_paren(text: str, start: int) -> int | None:
    """Posición del paréntesis que cierra el que abre en ``start`` (texto enmascarado)."""
    depth = 0
    for k in range(start, len(text)):
        if text[k] == "(":
            depth += 1
        elif text[k] == ")":
            depth -= 1
            if depth == 0:
                return k
    return None


def _modifiers(chain: str) -> list[str]:
    return [part.strip() for part in chain.split(".") if part.strip()]


@dataclass(frozen=True)
class _JsBlock:
    """Un ``describe`` o una prueba del frontend, con lo que abarca y sus marcadores."""

    is_test: bool
    start: int
    end: int
    line: int
    tags: _Tags


def _title_arguments(masked: _MaskedJs, paren: int, modifiers: list[str]) -> int | None:
    """Salta las listas de ``.each(...)`` o ``.skipIf(...)`` hasta la del título."""
    while modifiers and modifiers[-1] in _JS_TABLE_MODIFIERS:
        close = _closing_paren(masked.text, paren)
        if close is None:
            return None
        chain = _JS_CHAIN_RE.match(masked.text, close + 1)
        if chain is None:
            return None
        modifiers = _modifiers(chain.group(1))
        paren = chain.end() - 1
    return paren


def _js_blocks(source: str, rel: str, scan: Scan) -> list[_JsBlock]:
    masked = _JsMasker(source).run()
    text = masked.text
    blocks: list[_JsBlock] = []
    for call in _JS_CALL_RE.finditer(text):
        modifiers = _modifiers(call.group(2))
        is_test = call.group(1) != "describe"
        if is_test and modifiers and modifiers[0] == "describe":
            is_test, modifiers = False, modifiers[1:]
        if is_test and modifiers and modifiers[0] in _JS_NOT_A_TEST:
            continue
        paren = _title_arguments(masked, call.end() - 1, modifiers)
        if paren is None:
            continue
        title_at = paren + 1
        while title_at < len(text) and text[title_at].isspace():
            title_at += 1
        title_end = masked.literals.get(title_at)
        if title_end is None:
            continue  # el título no es una cadena literal: no se reconoce como prueba
        end = _closing_paren(text, paren)
        end = len(text) if end is None else end
        body = _JS_BODY_RE.search(text, title_end, end)
        options = source[title_end : end if body is None else body.start()]
        line = source.count("\n", 0, title_at) + 1
        found = [
            (m.group(1), m.group(2))
            for regex, part in (
                (FRONTEND_INLINE_RE, source[title_at + 1 : title_end]),
                (FRONTEND_ANNOTATION_RE, options),
            )
            for m in regex.finditer(part)
        ]
        if _UNQUOTED_MARKER_RE.search(source, title_at + 1, title_end):
            scan.errors.append(
                f"{rel}:{line}: marcador sin comillas en el título; se escribe req('ID')"
            )
        infra = [value.strip() for kind, value in found if kind == "infra"]
        if not all(infra):
            scan.errors.append(f"{rel}:{line}: infra() necesita el motivo")
        tags = _Tags(any(kind == "req" for kind, _ in found), tuple(r for r in infra if r))
        blocks.append(_JsBlock(is_test, paren, end, line, tags))
    return blocks


def scan_frontend_source(source: str, rel: str) -> Scan:
    """Lee los marcadores y las pruebas de un fichero de Vitest o Playwright."""
    scan = Scan()
    for lineno, line in enumerate(source.splitlines(), start=1):
        for regex in (FRONTEND_INLINE_RE, FRONTEND_ANNOTATION_RE):
            for match in regex.finditer(line):
                if match.group(1) in TRACE_KINDS:
                    scan.markers.append(
                        MarkerUse(match.group(1), match.group(2), f"{rel}:{lineno}")
                    )
    blocks = _js_blocks(source, rel, scan)
    describes = [b for b in blocks if not b.is_test]
    for test in (b for b in blocks if b.is_test):
        tags = test.tags
        for outer in describes:
            if outer.start < test.start < outer.end:
                tags = tags.inherit(outer.tags)
        _classify(scan, f"{rel}:{test.line}", tags)
    return scan


def _frontend_files(frontend_dir: Path) -> Iterator[Path]:
    for dirpath, dirnames, filenames in os.walk(frontend_dir):
        dirnames[:] = sorted(d for d in dirnames if d not in FRONTEND_SKIP_DIRS)
        for name in sorted(filenames):
            if FRONTEND_TEST_RE.search(name):
                yield Path(dirpath) / name


def scan_frontend(frontend_dir: Path) -> Scan:
    """Recorre las pruebas del frontend. Si ``frontend_dir`` no existe, se ignora."""
    scan = Scan()
    if not frontend_dir.is_dir():
        return scan
    base = frontend_dir.parent
    for path in _frontend_files(frontend_dir):
        rel = path.relative_to(base).as_posix()
        source = _read(path, rel, scan)
        if source is not None:
            scan.extend(scan_frontend_source(source, rel))
    return scan


# --- Matriz -------------------------------------------------------------------


@dataclass(frozen=True)
class UnknownMarker:
    """Un marcador que cita algo que no existe."""

    kind: str
    value: str
    test: str
    reason: str


@dataclass
class Report:
    """Resultado del cruce entre la especificación y las pruebas."""

    spec: str
    requirements: list[str]
    user_stories: list[str]
    covered: dict[str, list[str]]
    uncovered: list[str]
    partial: dict[str, str]
    unknown: list[UnknownMarker]
    owasp_covered: dict[str, list[str]]
    owasp_ci: list[CiCoverage]
    owasp_uncovered: list[str]
    untagged_tests: list[str]
    infra_tests: list[InfraUse]
    errors: list[str]

    def failures(self, *, strict: bool) -> list[str]:
        """Motivos por los que ``--check`` (o ``--check --strict``) falla."""
        reasons: list[str] = []
        if self.unknown:
            reasons.append(f"{len(self.unknown)} marcadores citan IDs o categorías inexistentes")
        if self.untagged_tests:
            reasons.append(f"{len(self.untagged_tests)} pruebas sin marcador req ni infra")
        if self.errors:
            reasons.append(f"{len(self.errors)} errores de análisis")
        if strict:
            if self.uncovered:
                reasons.append(f"{len(self.uncovered)} requisitos sin prueba")
            if self.owasp_uncovered:
                reasons.append(
                    f"{len(self.owasp_uncovered)} categorías OWASP sin prueba ni etapa de CI"
                )
        return reasons


def _append_unique(mapping: dict[str, list[str]], key: str, test: str) -> None:
    tests = mapping.setdefault(key, [])
    if test not in tests:
        tests.append(test)


def _check_ci_coverage(
    ci: Sequence[CiCoverage], ci_jobs: Collection[str] | None, ci_label: str
) -> tuple[list[CiCoverage], list[str]]:
    """Separa las entradas de ``CI_COVERAGE`` válidas de los errores que causan las demás.

    Una entrada vale si su categoría existe, si dice qué etapas la cubren y si su
    job existe en el workflow de CI. Si el workflow no se pudo leer, no vale
    ninguna.
    """
    if not ci:
        return [], []
    if ci_jobs is None:
        return [], [
            f"No se puede leer {ci_label}: no se reconoce ninguna cobertura por etapas de CI"
        ]
    valid: list[CiCoverage] = []
    errors: list[str] = []
    for entry in ci:
        where = f"Cobertura por CI de {entry.category} con el job {entry.job}"
        problems: list[str] = []
        if entry.category not in OWASP_CATEGORIES:
            problems.append("no es una categoría OWASP 2025 (A01-A10, LLM01-LLM10)")
        if entry.job not in ci_jobs:
            problems.append(f"el job no existe en {ci_label}")
        if not entry.stages.strip():
            problems.append("no dice qué etapas la cubren")
        if problems:
            errors.append(f"{where}: {'; '.join(problems)}")
        else:
            valid.append(entry)
    return valid, errors


def build_report(
    spec: Spec,
    scan: Scan,
    spec_label: str,
    partial: Mapping[str, str] | None = None,
    *,
    ci: Sequence[CiCoverage] = (),
    ci_jobs: Collection[str] | None = None,
    ci_label: str = "ci.yml",
) -> Report:
    """Cruza los identificadores de la especificación con los marcadores.

    ``ci`` son las categorías OWASP declaradas como cubiertas por etapas de CI y
    ``ci_jobs``, los ids de los jobs del workflow (``None`` si no se pudo leer).
    """
    requirements = set(spec.requirements)
    user_stories = set(spec.user_stories)
    covered: dict[str, list[str]] = {}
    owasp: dict[str, list[str]] = {}
    unknown: list[UnknownMarker] = []
    for marker in scan.markers:
        if marker.kind == "req":
            if marker.value in requirements:
                _append_unique(covered, marker.value, marker.test)
                continue
            reason = (
                "es una historia de usuario; las HU no llevan marcador"
                if marker.value in user_stories
                else "no existe en la especificación"
            )
        elif marker.value in OWASP_CATEGORIES:
            _append_unique(owasp, marker.value, marker.test)
            continue
        else:
            reason = "no es una categoría OWASP 2025 (A01-A10, LLM01-LLM10)"
        unknown.append(UnknownMarker(marker.kind, marker.value, marker.test, reason))
    declared = dict(partial or {})
    errors = [f"ID repetido en la especificación: {d}" for d in spec.duplicates]
    errors += [
        f"Cobertura parcial declarada de un ID que no está en la especificación: {r}"
        for r in declared
        if r not in requirements
    ]
    ci_valid, ci_errors = _check_ci_coverage(ci, ci_jobs, ci_label)
    errors += ci_errors
    by_ci = {entry.category for entry in ci_valid}
    return Report(
        spec=spec_label,
        requirements=list(spec.requirements),
        user_stories=list(spec.user_stories),
        covered={r: covered[r] for r in spec.requirements if r in covered},
        uncovered=[r for r in spec.requirements if r not in covered],
        partial={r: declared[r] for r in spec.requirements if r in declared},
        unknown=unknown,
        owasp_covered={c: owasp[c] for c in OWASP_CATEGORIES if c in owasp},
        owasp_ci=sorted(ci_valid, key=lambda e: OWASP_CATEGORIES.index(e.category)),
        owasp_uncovered=[c for c in OWASP_CATEGORIES if c not in owasp and c not in by_ci],
        untagged_tests=list(scan.untagged),
        infra_tests=list(scan.infra),
        errors=[*errors, *scan.errors],
    )


# --- Salida -------------------------------------------------------------------


def _wrap(items: Sequence[str]) -> str:
    return textwrap.fill(
        ", ".join(items),
        width=100,
        initial_indent="    ",
        subsequent_indent="    ",
        break_on_hyphens=False,
    )


def _infra_groups(infra: Sequence[InfraUse]) -> list[str]:
    """Agrupa las pruebas ``infra`` por fichero y motivo: «fichero (N): motivo»."""
    groups: dict[tuple[str, str], int] = {}
    for use in infra:
        path = re.split(r"::|:(?=\d+$)", use.test, maxsplit=1)[0]
        groups[path, use.reason] = groups.get((path, use.reason), 0) + 1
    return [f"    {path} ({count}): {reason}" for (path, reason), count in groups.items()]


def _ci_lines(entries: Sequence[CiCoverage]) -> list[str]:
    """Las entradas de ``CI_COVERAGE`` por categoría: «A03  job: etapas» y lo que falta."""
    lines: list[str] = []
    previous = ""
    for entry in entries:
        label = entry.category if entry.category != previous else ""
        previous = entry.category
        lines.append(f"    {label:<5}  {entry.job}: {entry.stages}")
        if entry.missing:
            lines.append(f"    {'':<5}  falta: {entry.missing}")
    return lines


def render_text(report: Report, *, check: bool, strict: bool) -> str:
    counts = ", ".join(
        f"{fam} {sum(1 for r in report.requirements if family(r) == fam)}" for fam in FAMILIES
    )
    total = len(report.requirements)
    lines = [
        f"Trazabilidad: {report.spec}",
        (
            f"  Requisitos: {total} ({counts}). Historias de usuario: "
            f"{len(report.user_stories)}, se verifican a través de sus requisitos "
            "y no llevan marcador."
        ),
        "",
        f"Requisitos con prueba ({len(report.covered)} de {total}):",
    ]
    width = max((len(r) for r in report.covered), default=0)
    lines += [f"    {r:<{width}}  {', '.join(tests)}" for r, tests in report.covered.items()]
    lines.append(f"Requisitos sin prueba ({len(report.uncovered)}):")
    if report.uncovered:
        lines.append(_wrap(report.uncovered))
    lines.append(f"Cobertura parcial declarada, que --strict no ve ({len(report.partial)}):")
    width = max((len(r) for r in report.partial), default=0)
    lines += [f"    {r:<{width}}  {why}" for r, why in report.partial.items()]
    lines.append(f"Pruebas que citan IDs o categorías inexistentes ({len(report.unknown)}):")
    lines += [f'    {u.kind}("{u.value}") en {u.test}: {u.reason}' for u in report.unknown]
    lines.append(f"Pruebas sin marcador req ni infra ({len(report.untagged_tests)}):")
    lines += [f"    {t}" for t in report.untagged_tests]
    lines.append(f"Pruebas de infraestructura, sin requisito (infra: {len(report.infra_tests)}):")
    lines += _infra_groups(report.infra_tests)
    lines += [
        "",
        (
            f"OWASP (ADR-021): {len(report.owasp_covered)} de {len(OWASP_CATEGORIES)} "
            "categorías con prueba."
        ),
    ]
    lines += [f"    {c:<5}  {', '.join(tests)}" for c, tests in report.owasp_covered.items()]
    ci_categories = list(dict.fromkeys(e.category for e in report.owasp_ci))
    lines.append(
        "  Cubiertas por etapas de CI, que --strict acepta porque su job existe en ci.yml "
        f"({len(ci_categories)}):"
    )
    lines += _ci_lines(report.owasp_ci)
    if report.owasp_uncovered:
        lines.append("  Sin prueba ni etapa de CI:")
        lines.append(_wrap(report.owasp_uncovered))
    if report.errors:
        lines += ["", f"Errores ({len(report.errors)}):"]
        lines += [f"    {e}" for e in report.errors]
    if check:
        mode = "--check --strict" if strict else "--check"
        reasons = report.failures(strict=strict)
        lines += ["", f"{mode}: " + ("falla: " + "; ".join(reasons) if reasons else "correcto")]
    return "\n".join(lines)


def render_json(report: Report, *, check: bool, strict: bool) -> str:
    data: dict[str, object] = asdict(report)
    if check:
        reasons = report.failures(strict=strict)
        data["check"] = {"strict": strict, "ok": not reasons, "failures": reasons}
    return json.dumps(data, ensure_ascii=False, indent=2)


# --- CLI ----------------------------------------------------------------------


def _label(path: Path) -> str:
    try:
        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Matriz de trazabilidad entre docs/01-especificacion.md y las pruebas.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help=(
            "sale con 1 si una prueba cita un ID o una categoría OWASP inexistente, "
            "o si no lleva req ni infra"
        ),
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="con --check, falla también si falta prueba de un requisito o categoría OWASP",
    )
    parser.add_argument("--json", action="store_true", help="saca el resultado en JSON")
    parser.add_argument("--spec", type=Path, default=DEFAULT_SPEC, help="especificación")
    parser.add_argument("--tests", type=Path, default=DEFAULT_TESTS, help="pruebas del backend")
    parser.add_argument("--frontend", type=Path, default=DEFAULT_FRONTEND, help="raíz del frontend")
    parser.add_argument(
        "--ci", type=Path, default=DEFAULT_CI, help="workflow de CI con los jobs de CI_COVERAGE"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    check: bool = args.check
    strict: bool = args.strict
    spec_path: Path = args.spec
    tests_dir: Path = args.tests
    frontend_dir: Path = args.frontend
    ci_path: Path = args.ci
    if strict and not check:
        parser.error("--strict solo se usa junto con --check")
    try:
        spec_text = spec_path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"No se puede leer la especificación {spec_path}: {exc}", file=sys.stderr)
        return 2
    scan = scan_backend(tests_dir)
    scan.extend(scan_frontend(frontend_dir))
    try:
        ci_jobs: tuple[str, ...] | None = parse_ci_jobs(ci_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        ci_jobs = None
    # Las listas se leen aquí y no como valor por defecto: las pruebas de la
    # herramienta, con su especificación de ejemplo, las sustituyen.
    report = build_report(
        parse_spec(spec_text),
        scan,
        _label(spec_path),
        PARTIAL_COVERAGE,
        ci=CI_COVERAGE,
        ci_jobs=ci_jobs,
        ci_label=_label(ci_path),
    )
    render = render_json if args.json else render_text
    print(render(report, check=check, strict=strict))
    return 1 if check and report.failures(strict=strict) else 0


if __name__ == "__main__":
    sys.exit(main())
