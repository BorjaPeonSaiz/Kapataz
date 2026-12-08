"""Dataset de recuperación (``evals/retrieval/``): carga, etiquetas del generador y comprobación.

Uso, desde ``backend/``::

    uv run python tools/retrieval_dataset.py --check     # la verdad casa con el generador
    uv run python tools/retrieval_dataset.py --derive    # relevantes que salen de cada regla

La metodología está en ``docs/04-evaluacion-ia.md`` §4.3 y el formato, en
``evals/retrieval/README.md``. Resumen:

- **Corpus:** la demo sintética indexada, que son las facturas **aprobadas**
  del histórico de cada profesional (RN-08): las de ``evals/extraction`` que
  no son trampa, no son «otro» y no tienen motivos de revisión esperados. Es
  lo que carga ``seed_demo`` como aprobado (``demo_history``).
- **Identificador estable de un documento:** ``<profesional>/doc-NNN``, el
  ``id`` de su verdad de referencia y el nombre de su PDF en ``samples/``.
  Lo fija el generador con la semilla; nunca es un UUID de la base de datos.
- **Verdad:** cada consulta lleva una **regla** sobre las etiquetas del
  generador (tipo de trabajo, cliente, clase de cliente, conceptos del
  catálogo y número de certificación) y una **revisión a mano** que añade o
  quita documentos con su motivo. ``relevant`` es el resultado, escrito en el
  fichero para que se lea sin ejecutar nada.
- **Comprobación** (``--check`` y ``tests/unit/tools/test_retrieval_dataset.py``):
  vuelve a derivar cada lista con el generador de hoy y falla si no coincide
  con la escrita, si el manifiesto de ``evals/extraction`` ha cambiado o si
  una regla cita una etiqueta que ya no existe. Si el generador cambia, la
  verdad hay que revisarla otra vez a mano; esta comprobación es la que avisa.
- **Partición de prueba a ciegas** (``queries-test.json``, Borja, 02/12/2026):
  40 consultas escritas sin ver ningún resultado. ``check_test_set`` la
  comprueba igual que ``queries.json`` y, además, que todas son de prueba y
  que ningún id ni ningún texto (en la misma cuenta) repite uno de
  ``queries.json``.
- **Prueba a ciegas de extremo a extremo** (``queries-e2e-test.json``, hueco 21
  de docs/04 §9): otras 40 consultas de prueba, escritas a ciegas en el
  Bloque 6 para medir el agente con la búsqueda (recall@5 ≥ 0,85 de extremo a
  extremo). ``check_blind_set`` la comprueba como la anterior y, además, que no
  repite ningún id ni ningún texto de ``queries.json`` ni de
  ``queries-test.json``.

El contenido de ``evals/`` y ``samples/`` es dato de prueba no confiable: aquí
solo se leen campos con forma conocida y ningún texto se interpreta.
"""

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from functools import cache
from pathlib import Path
from typing import Final

from synthetic.build import build_dataset
from synthetic.catalogs import CATALOGS, JOBS
from synthetic.model import InvoiceData, ProfessionalDataset, Trade

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
RETRIEVAL_DIR: Final = REPO_ROOT / "evals" / "retrieval"
QUERIES_FILE: Final = RETRIEVAL_DIR / "queries.json"
# Las 40 de prueba, escritas a ciegas por otro agente (Borja, 02/12/2026). Solo
# se abren al medir la prueba, una vez y al final.
TEST_QUERIES_FILE: Final = RETRIEVAL_DIR / "queries-test.json"
# Las 40 de prueba de extremo a extremo del Bloque 6, también a ciegas (hueco
# 21 de docs/04 §9). Solo se abren al medir el agente con la búsqueda.
E2E_TEST_QUERIES_FILE: Final = RETRIEVAL_DIR / "queries-e2e-test.json"
EXTRACTION_DIR: Final = REPO_ROOT / "evals" / "extraction"
EXTRACTION_MANIFEST: Final = EXTRACTION_DIR / "manifest.json"

SCHEMA_VERSION: Final = 1
# docs/04 §4.3: 60 de desarrollo en QUERIES_FILE y 40 de prueba en
# TEST_QUERIES_FILE (Borja, 02/12/2026; antes, 20 y 40 en un solo fichero).
DEV_QUERIES: Final = 60
TEST_QUERIES: Final = 40

_DOCUMENT_ID = re.compile(r"^(electricista|albanil)/doc-\d{3}$")
_CERTIFICATION = re.compile(r"^Certificación n\.º (\d+) de la obra «(.+)»$")

EXIT_OK: Final = 0
EXIT_MISMATCH: Final = 1


class Split(StrEnum):
    """Partición de una consulta. Las de prueba solo se miden al final (docs/04 §4.3)."""

    DEV = "desarrollo"
    TEST = "prueba"


class QueryKind(StrEnum):
    """Para qué está la consulta. Solo sirve para leer los resultados por grupos."""

    # Descripción libre del trabajo con otras palabras («baño completo»).
    PARAPHRASE = "parafrasis"
    # Trabajo y clase de cliente («cuadro eléctrico comunidad»).
    JOB_AND_CUSTOMER = "trabajo_y_cliente"
    # Nombre de un cliente, solo o con el trabajo.
    PROPER_NAME = "nombre_propio"
    # Material, norma o término del oficio («magnetotérmico», «autonivelante»).
    TECHNICAL = "concepto_tecnico"
    # Ningún documento es relevante: la búsqueda no debe inventar.
    NO_RELEVANT = "sin_relevantes"


class DatasetError(Exception):
    """El dataset no tiene la forma esperada. El mensaje cita la consulta y el campo."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Rule:
    """Regla sobre las etiquetas del generador: cada campo presente tiene que cumplirse (Y).

    Dentro de un campo basta con uno de los valores (O). Un campo ausente no filtra.
    """

    jobs: frozenset[str] | None = None
    customers: frozenset[str] | None = None
    recipient_types: frozenset[str] | None = None
    contractor: bool | None = None
    catalog_any: frozenset[str] | None = None
    certification: frozenset[int] | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class Review:
    """Revisión a mano: documentos que se añaden o se quitan a lo que da la regla, y por qué."""

    add: frozenset[str] = frozenset()
    remove: frozenset[str] = frozenset()
    note: str = ""


@dataclass(frozen=True, slots=True, kw_only=True)
class Query:
    id: str
    split: Split
    trade: Trade
    kind: QueryKind
    text: str
    rule: Rule | None
    review: Review
    relevant: frozenset[str]


@dataclass(frozen=True, slots=True, kw_only=True)
class Dataset:
    schema_version: int
    seed: int
    extraction_dataset_sha256: str
    queries: tuple[Query, ...]
    sha256: str

    def split(self, split: Split | None) -> tuple[Query, ...]:
        return tuple(q for q in self.queries if split is None or q.split is split)


@dataclass(frozen=True, slots=True, kw_only=True)
class CorpusDocument:
    """Una factura aprobada de la demo con sus etiquetas del generador."""

    id: str
    trade: Trade
    job: str
    certification: int | None
    customer: str
    recipient_type: str
    contractor: bool
    catalog: frozenset[str]


# ------------------------------------------------------------------ carga


def load_dataset(path: Path = QUERIES_FILE) -> Dataset:
    raw_bytes = path.read_bytes()
    data = _object(json.loads(raw_bytes.decode("utf-8")), "dataset")
    if data.get("schema_version") != SCHEMA_VERSION:
        msg = f"{path.name}: se espera schema_version = {SCHEMA_VERSION}."
        raise DatasetError(msg)
    queries = tuple(_query(item) for item in _list(data.get("queries"), "queries"))
    ids = [query.id for query in queries]
    if len(set(ids)) != len(ids):
        raise DatasetError("Hay consultas con el mismo id.")
    return Dataset(
        schema_version=SCHEMA_VERSION,
        seed=_int(data.get("seed"), "seed"),
        extraction_dataset_sha256=_text(
            data.get("extraction_dataset_sha256"), "extraction_dataset_sha256"
        ),
        queries=queries,
        sha256=hashlib.sha256(raw_bytes).hexdigest(),
    )


def _query(value: object) -> Query:
    item = _object(value, "queries[]")
    query_id = _text(item.get("id"), "id")
    where = f"consulta {query_id}"
    rule_value = item.get("rule")
    review = _object(item.get("review", {}), f"{where}: review")
    relevant = frozenset(_documents(item.get("relevant"), f"{where}: relevant"))
    return Query(
        id=query_id,
        split=Split(_text(item.get("split"), f"{where}: split")),
        trade=Trade(_text(item.get("trade"), f"{where}: trade")),
        kind=QueryKind(_text(item.get("kind"), f"{where}: kind")),
        text=_text(item.get("text"), f"{where}: text"),
        rule=None if rule_value is None else _rule(rule_value, where),
        review=Review(
            add=frozenset(_documents(review.get("add", []), f"{where}: review.add")),
            remove=frozenset(_documents(review.get("remove", []), f"{where}: review.remove")),
            note=_text(review.get("note", ""), f"{where}: review.note"),
        ),
        relevant=relevant,
    )


_RULE_FIELDS: Final = frozenset(
    {"jobs", "customers", "recipient_types", "contractor", "catalog_any", "certification"}
)


def _rule(value: object, where: str) -> Rule:
    rule = _object(value, f"{where}: rule")
    unknown = set(rule) - _RULE_FIELDS
    if unknown or not rule:
        msg = f"{where}: la regla tiene campos desconocidos o está vacía."
        raise DatasetError(msg)

    def texts(key: str) -> frozenset[str] | None:
        if key not in rule:
            return None
        return frozenset(_text(v, f"{where}: rule.{key}") for v in _list(rule[key], key))

    contractor = rule.get("contractor")
    if contractor is not None and not isinstance(contractor, bool):
        msg = f"{where}: rule.contractor es true o false."
        raise DatasetError(msg)
    certification = None
    if "certification" in rule:
        certification = frozenset(
            _int(v, f"{where}: rule.certification")
            for v in _list(rule["certification"], "certification")
        )
    return Rule(
        jobs=texts("jobs"),
        customers=texts("customers"),
        recipient_types=texts("recipient_types"),
        contractor=contractor,
        catalog_any=texts("catalog_any"),
        certification=certification,
    )


def _documents(value: object, where: str) -> list[str]:
    documents = [_text(item, where) for item in _list(value, where)]
    for document in documents:
        if _DOCUMENT_ID.fullmatch(document) is None:
            msg = f"{where}: «{document}» no es <profesional>/doc-NNN."
            raise DatasetError(msg)
    if len(set(documents)) != len(documents):
        msg = f"{where}: hay documentos repetidos."
        raise DatasetError(msg)
    return documents


# ------------------------------------------------------------------ corpus


def extraction_dataset_sha256(manifest: Path = EXTRACTION_MANIFEST) -> str:
    data = _object(json.loads(manifest.read_text(encoding="utf-8")), "manifest")
    return _text(data.get("dataset_sha256"), "manifest.dataset_sha256")


def extraction_seed(manifest: Path = EXTRACTION_MANIFEST) -> int:
    data = _object(json.loads(manifest.read_text(encoding="utf-8")), "manifest")
    return _int(data.get("seed"), "manifest.seed")


@cache
def corpus(seed: int, truth_dir: Path = EXTRACTION_DIR) -> Mapping[str, CorpusDocument]:
    """Las facturas aprobadas de la demo de los dos profesionales, por id estable.

    Aprobada es lo que ``demo_history`` carga como aprobado: factura, sin
    trampa y sin motivos de revisión esperados. Las etiquetas salen del
    generador (``build_dataset``), no del texto del PDF.
    """
    dataset = build_dataset(seed)
    documents: dict[str, CorpusDocument] = {}
    for professional in dataset.professionals:
        trade = professional.professional.trade
        for spec in professional.documents:
            path = truth_dir / trade.value / f"{spec.doc_id}.json"
            truth = _object(json.loads(path.read_text(encoding="utf-8")), path.name)
            if not _approved(truth):
                continue
            invoice = spec.invoice
            if invoice is None or truth.get("id") != f"{trade.value}/{spec.doc_id}":
                msg = f"{trade.value}/{spec.doc_id}: la verdad no es la factura del generador."
                raise DatasetError(msg)
            printed = _object(truth.get("extraction"), "extraction")
            if printed.get("number") != invoice.number:
                msg = f"{trade.value}/{spec.doc_id}: el número no es el del generador."
                raise DatasetError(msg)
            document = _corpus_document(professional, trade, spec.doc_id, invoice)
            documents[document.id] = document
    return documents


def _approved(truth: Mapping[str, object]) -> bool:
    return (
        truth.get("document_type") == "factura"
        and truth.get("is_trap") is False
        and truth.get("trap") is None
        and truth.get("expected_review_reasons") == []
    )


def _corpus_document(
    professional: ProfessionalDataset, trade: Trade, doc_id: str, invoice: InvoiceData
) -> CorpusDocument:
    job, certification = job_label(trade, invoice.subject)
    customer = professional.customer(invoice.customer_key)
    return CorpusDocument(
        id=f"{trade.value}/{doc_id}",
        trade=trade,
        job=job,
        certification=certification,
        customer=customer.key,
        recipient_type=customer.recipient_type.value,
        contractor=customer.is_contractor,
        catalog=frozenset(line.catalog_key for line in invoice.lines if line.catalog_key),
    )


def job_label(trade: Trade, subject: str) -> tuple[str, int | None]:
    """El tipo de trabajo (asunto de la plantilla) y, si es una certificación, su número."""
    match = _CERTIFICATION.fullmatch(subject)
    job, certification = (match.group(2), int(match.group(1))) if match else (subject, None)
    if job not in job_subjects(trade):
        msg = f"El asunto de una factura de {trade.value} no es de ninguna plantilla."
        raise DatasetError(msg)
    return job, certification


def job_subjects(trade: Trade) -> frozenset[str]:
    return frozenset(template.subject for template in JOBS[trade])


# ------------------------------------------------------------------ derivar y comprobar


def matches(rule: Rule, document: CorpusDocument) -> bool:
    checks = (
        rule.jobs is None or document.job in rule.jobs,
        rule.customers is None or document.customer in rule.customers,
        rule.recipient_types is None or document.recipient_type in rule.recipient_types,
        rule.contractor is None or document.contractor is rule.contractor,
        rule.catalog_any is None or bool(document.catalog & rule.catalog_any),
        rule.certification is None or document.certification in rule.certification,
    )
    return all(checks)


def derive(query: Query, documents: Mapping[str, CorpusDocument]) -> frozenset[str]:
    """Los relevantes de la consulta: los de su regla en su profesional, más y menos la revisión."""
    own = {key: doc for key, doc in documents.items() if doc.trade is query.trade}
    from_rule = (
        set()
        if query.rule is None
        else {key for key, doc in own.items() if matches(query.rule, doc)}
    )
    return frozenset((from_rule | query.review.add) - query.review.remove)


def check(dataset: Dataset, *, manifest: Path = EXTRACTION_MANIFEST) -> list[str]:
    """Los problemas del dataset frente al generador de hoy. Vacía si casa."""
    problems: list[str] = []
    current_hash = extraction_dataset_sha256(manifest)
    if dataset.extraction_dataset_sha256 != current_hash:
        problems.append(
            "evals/extraction ha cambiado (dataset_sha256 distinto): la verdad de "
            "recuperación se revisó sobre otro corpus. Revisa cada consulta a mano y "
            "actualiza extraction_dataset_sha256."
        )
    if dataset.seed != extraction_seed(manifest):
        problems.append("La semilla del dataset no es la de evals/extraction/manifest.json.")
    splits = [query.split for query in dataset.queries]
    counts = (splits.count(Split.DEV), splits.count(Split.TEST))
    if counts not in {(DEV_QUERIES, 0), (0, TEST_QUERIES)}:
        problems.append(
            f"Un fichero lleva solo las {DEV_QUERIES} consultas de desarrollo o solo las "
            f"{TEST_QUERIES} de prueba (docs/04 §4.3)."
        )
    documents = corpus(dataset.seed)
    for query in dataset.queries:
        problems.extend(_check_query(query, documents, seed=dataset.seed))
    return problems


def check_test_set(
    test_set: Dataset, dev_set: Dataset, *, manifest: Path = EXTRACTION_MANIFEST
) -> list[str]:
    """Los problemas de ``queries-test.json``, la prueba a ciegas. Vacía si casa.

    Lo mismo que ``check`` y, además: todas son de prueba, ningún id repite
    uno de ``queries.json`` y ningún texto repite, en la misma cuenta, uno de
    allí (sin distinguir mayúsculas, tildes ni espacios).
    """
    return check_blind_set(
        test_set, {QUERIES_FILE.name: dev_set}, name=TEST_QUERIES_FILE.name, manifest=manifest
    )


def check_blind_set(
    blind_set: Dataset,
    earlier: Mapping[str, Dataset],
    *,
    name: str,
    manifest: Path = EXTRACTION_MANIFEST,
) -> list[str]:
    """Los problemas de un fichero de prueba a ciegas frente a los anteriores. Vacía si casa.

    ``earlier`` va del nombre de cada fichero anterior a su dataset. Se
    comprueba lo mismo que ``check`` y, además, que todas son de prueba y que
    ningún id ni ningún texto (en la misma cuenta, sin distinguir mayúsculas,
    tildes ni espacios) repite uno de los ficheros anteriores.
    """
    problems = check(blind_set, manifest=manifest)
    if any(query.split is not Split.TEST for query in blind_set.queries):
        problems.append(f"{name} solo lleva consultas de prueba.")
    for earlier_name, earlier_set in earlier.items():
        ids = {query.id for query in earlier_set.queries}
        texts = {(query.trade, _normalized(query.text)) for query in earlier_set.queries}
        for query in blind_set.queries:
            if query.id in ids:
                problems.append(f"{query.id}: el id ya es de una consulta de {earlier_name}.")
            if (query.trade, _normalized(query.text)) in texts:
                problems.append(f"{query.id}: el texto repite una consulta de {earlier_name}.")
    return problems


def _normalized(text: str) -> str:
    without_accents = "".join(
        char for char in unicodedata.normalize("NFD", text) if not unicodedata.combining(char)
    )
    return " ".join(without_accents.casefold().split())


def _check_query(
    query: Query, documents: Mapping[str, CorpusDocument], *, seed: int
) -> Iterable[str]:
    where = f"{query.id}"
    if query.rule is not None:
        unknown = _unknown_labels(query.trade, query.rule, customer_keys(seed, query.trade))
        yield from (f"{where}: {problem}" for problem in unknown)
    for document in query.review.add | query.review.remove | query.relevant:
        if document not in documents:
            yield f"{where}: {document} no es una factura aprobada de la demo."
        elif documents[document].trade is not query.trade:
            yield f"{where}: {document} es de otro profesional."
    if (query.kind is QueryKind.NO_RELEVANT) != (not query.relevant):
        yield f"{where}: solo las consultas «sin_relevantes» van sin relevantes."
    derived = derive(query, documents)
    if derived != query.relevant:
        missing = sorted(derived - query.relevant)
        extra = sorted(query.relevant - derived)
        yield (
            f"{where}: la verdad ya no casa con el generador (faltan {missing}, "
            f"sobran {extra}). Revísala a mano."
        )


@cache
def customer_keys(seed: int, trade: Trade) -> frozenset[str]:
    """Las claves de cliente del generador (``<profesional>-cNN``), estables con la semilla."""
    return frozenset(c.key for c in build_dataset(seed).professional(trade).customers)


def _unknown_labels(trade: Trade, rule: Rule, customers: frozenset[str]) -> Iterable[str]:
    catalog = {entry.key for entry in CATALOGS[trade]}
    if rule.jobs is not None and (unknown := rule.jobs - job_subjects(trade)):
        yield f"trabajos que no existen: {sorted(unknown)}"
    if rule.catalog_any is not None and (unknown := rule.catalog_any - catalog):
        yield f"conceptos del catálogo que no existen: {sorted(unknown)}"
    if rule.customers is not None and (unknown := rule.customers - customers):
        yield f"clientes que no existen: {sorted(unknown)}"
    kinds = {"private", "community", "business"}
    if rule.recipient_types is not None and (unknown := rule.recipient_types - kinds):
        yield f"clases de cliente que no existen: {sorted(unknown)}"


# ------------------------------------------------------------------ utilidades


def _object(value: object, where: str) -> dict[str, object]:
    if not isinstance(value, dict):
        msg = f"{where}: se espera un objeto."
        raise DatasetError(msg)
    return value


def _list(value: object, where: str) -> list[object]:
    if not isinstance(value, list):
        msg = f"{where}: se espera una lista."
        raise DatasetError(msg)
    return value


def _text(value: object, where: str) -> str:
    if not isinstance(value, str):
        msg = f"{where}: se espera un texto."
        raise DatasetError(msg)
    return value


def _int(value: object, where: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        msg = f"{where}: se espera un entero."
        raise DatasetError(msg)
    return value


# ------------------------------------------------------------------ la orden


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true", help="comprueba la verdad")
    action.add_argument(
        "--derive", action="store_true", help="escribe los relevantes de cada regla"
    )
    args = parser.parse_args(argv)
    dataset = load_dataset()
    test_set = load_dataset(TEST_QUERIES_FILE)
    e2e_set = load_dataset(E2E_TEST_QUERIES_FILE)
    if args.derive:
        documents = corpus(dataset.seed)
        for query in (*dataset.queries, *test_set.queries, *e2e_set.queries):
            derived = sorted(derive(query, documents))
            sys.stdout.write(f"{query.id}\t{len(derived)}\t{json.dumps(derived)}\n")
        return EXIT_OK
    problems = [
        *(f"{QUERIES_FILE.name}: {problem}" for problem in check(dataset)),
        *(f"{TEST_QUERIES_FILE.name}: {problem}" for problem in check_test_set(test_set, dataset)),
        *(
            f"{E2E_TEST_QUERIES_FILE.name}: {problem}"
            for problem in check_blind_set(
                e2e_set,
                {QUERIES_FILE.name: dataset, TEST_QUERIES_FILE.name: test_set},
                name=E2E_TEST_QUERIES_FILE.name,
            )
        ),
    ]
    for problem in problems:
        sys.stdout.write(f"{problem}\n")
    if problems:
        return EXIT_MISMATCH
    for path, checked in (
        (QUERIES_FILE, dataset),
        (TEST_QUERIES_FILE, test_set),
        (E2E_TEST_QUERIES_FILE, e2e_set),
    ):
        sys.stdout.write(
            f"{path.name} casa con el generador: {len(checked.queries)} consultas, "
            f"sha256 {checked.sha256}.\n"
        )
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
