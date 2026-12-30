"""Medición de la recuperación RAG sobre la demo sintética (docs/04-evaluacion-ia.md §4.3).

Uso, desde ``backend/``, contra un PostgreSQL desechable con los roles de
``deploy/postgres-init/10-roles.sh`` y una base de datos cuyo nombre contiene
«medir» (la herramienta la vacía y la migra; nunca toca otra)::

    uv run python tools/measure_retrieval.py \\
        --database-url postgresql://kapataz_app:...@127.0.0.1:55461/kapataz_medir \\
        --migration-url postgresql://kapataz_owner:...@127.0.0.1:55461/kapataz_medir \\
        --model sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
    # las 40 de prueba (evals/retrieval/queries-test.json), una sola vez y al
    # final, con los tres candidatos en una orden:
    uv run python tools/measure_retrieval.py ... --split prueba --final \\
        --model sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2 \\
        --model jinaai/jina-embeddings-v2-base-es --model minishlab/potion-multilingual-128M
    # solo texto, sin modelo:
    uv run python tools/measure_retrieval.py ... --model none

Qué hace, por cada ejecución:

1. Vacía la base de datos (``downgrade base``) y la migra (``upgrade head``)
   con el rol propietario.
2. Crea una cuenta por profesional y carga su demo con ``seed_demo`` (el
   histórico aprobado de ``samples/``, RN-08) y la indexa con
   ``ReindexAccount`` y el modelo pedido, como ``kapataz-admin reindex``. El
   tiempo de ese indexado es **orientativo** (en el anfitrión y sin límites);
   el que cuenta para el umbral se mide en el contenedor con los límites del
   worker (``deploy/measure-reindex.sh``, ``docs/operacion/despliegue.md`` §12.4).
3. Lanza cada consulta de ``evals/retrieval/queries.json`` de la partición
   pedida en la cuenta de su profesional, en tres modos:

   - **híbrida:** ``SearchPort`` (``HybridPostgresSearch``) con el modelo, tal
     cual la usa la app;
   - **solo texto:** ``SearchPort`` sin modelo (``SearchMode.TEXT_ONLY``), el
     mismo camino que sigue la app cuando el modelo falla;
   - **solo vectores:** ``SearchPort`` no tiene ese modo, y no se le añade
     (decisión de la fase 3). El arnés pide al adaptador sus dos listas sin
     fusionar (``HybridPostgresSearch.candidate_lists``, fuera del puerto: la
     misma transacción con la cuenta fijada y RLS, las mismas consultas, el
     filtro por modelo y dimensión y los mismos topes por documento) y agrupa
     por documento la de vectores con **la misma fusión** (``fuse`` con la
     lista de texto vacía, que devuelve la otra lista en su orden). Para
     comprobar que es fiel, el arnés fusiona también las dos listas y exige
     que dé exactamente lo mismo que ``SearchPort`` en híbrida y en solo
     texto; si no, se para.

4. Calcula recall@5 capado, recall@5 sin capar y MRR@5 por modo (las consultas
   sin relevantes no cuentan y se revisan aparte), la latencia de
   ``SearchPort`` por consulta (p50 y p95) y deja un JSON en
   ``evals/retrieval/results/``.

Repite el bucle de consultas ``--repeat`` veces (2 por defecto: docs/04 §4.3
pide una segunda para comprobar que da lo mismo) y falla si alguna ordenación
cambia.

No llama a ninguna API de pago: los embeddings son locales (fastembed). El
contenido de ``evals/`` y ``samples/`` es dato de prueba no confiable.
"""

import argparse
import asyncio
import json
import math
import platform
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

import seed_demo
from kapataz.application.agent.similar_work import is_relevant
from kapataz.application.ports.embeddings import EmbeddingPort, Vector
from kapataz.application.ports.search import (
    DEFAULT_RESULTS,
    SearchedDocumentId,
    SearchHit,
    SearchMode,
    SearchQuery,
)
from kapataz.application.search.fusion import RRF_K, FusedDocument, fuse
from kapataz.application.use_cases.admin.reindex_account import ReindexAccount
from kapataz.application.use_cases.search.index_document import IndexHistoricalDocument
from kapataz.domain.accounts.model import Tenant, TenantId, TenantKind
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.infrastructure.clock import SystemClock
from kapataz.infrastructure.embeddings.local_embeddings import LocalEmbeddings
from kapataz.infrastructure.persistence.database import create_engine, to_async_url
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from kapataz.infrastructure.search.hybrid_postgres_search import HybridPostgresSearch
from kapataz.infrastructure.storage.local_file_storage import LocalFileStorage
from retrieval_dataset import (
    QUERIES_FILE,
    REPO_ROOT,
    TEST_QUERIES_FILE,
    Dataset,
    Query,
    QueryKind,
    Split,
    check,
    corpus,
    load_dataset,
)
from synthetic.model import Trade

ALEMBIC_INI: Final = Path(__file__).resolve().parents[1] / "alembic.ini"
RESULTS_DIR: Final = REPO_ROOT / "evals" / "retrieval" / "results"
MODELS_DIR: Final = REPO_ROOT / "models" / "embeddings"
# El corte de recall y MRR: los resultados de buscar_trabajos_similares (docs/04 §4.3).
CUTOFF: Final = DEFAULT_RESULTS
NO_MODEL: Final = "none"
# Solo se vacía una base de datos con esto en el nombre: nunca la de desarrollo.
DISPOSABLE_MARK: Final = "medir"
# Parámetros de la URL que cambian la base de datos sin cambiar su ruta: el
# dialecto asyncpg pasa la «query» de la URL a la conexión, así que
# «.../kapataz_medir?database=kapataz» se conectaría a «kapataz» (S5-06).
# libpq también admite «dbname» y «service».
_DATABASE_PARAMS: Final = frozenset({"database", "dbname", "service"})

EXIT_OK: Final = 0
EXIT_ERROR: Final = 1


class Mode:
    HYBRID: Final = "hibrida"
    TEXT: Final = "solo_texto"
    VECTOR: Final = "solo_vectores"


MODES: Final = (Mode.HYBRID, Mode.TEXT, Mode.VECTOR)


class MeasureError(Exception):
    """La medida no se puede hacer o no es fiable. El mensaje no lleva datos de la demo."""


# ------------------------------------------------------------------ métricas


@dataclass(frozen=True, slots=True)
class QueryScore:
    """Métricas de una consulta con al menos un relevante, con el corte en ``CUTOFF``."""

    recall: float
    recall_uncapped: float
    reciprocal_rank: float


@dataclass(frozen=True, slots=True)
class Metrics:
    """Media de las métricas sobre las consultas con relevantes (Q' de docs/04 §4.3)."""

    queries: int
    recall: float
    recall_uncapped: float
    mrr: float


def score_query(
    relevant: Iterable[str], ranked: Sequence[str], *, cutoff: int = CUTOFF
) -> QueryScore | None:
    """recall@k capado y sin capar y rango recíproco del primer relevante en los k primeros.

    - capado: |rel ∩ topk| / min(|rel|, k), que llega a 1 aunque haya más de k relevantes;
    - sin capar: |rel ∩ topk| / |rel|;
    - rango recíproco: 1 / posición del primer relevante, o 0 si no hay ninguno en los k.

    None si la consulta no tiene relevantes: ni recall ni MRR están definidos
    para ella, y se revisa aparte.
    """
    if cutoff < 1:
        raise ValueError("El corte es al menos 1.")
    relevant_set = frozenset(relevant)
    if not relevant_set:
        return None
    top = list(ranked[:cutoff])
    if len(set(top)) != len(top):
        raise MeasureError("Un documento aparece dos veces en los resultados.")
    hits = sum(document in relevant_set for document in top)
    first = next(
        (position for position, document in enumerate(top, start=1) if document in relevant_set),
        None,
    )
    return QueryScore(
        recall=hits / min(len(relevant_set), cutoff),
        recall_uncapped=hits / len(relevant_set),
        reciprocal_rank=0.0 if first is None else 1 / first,
    )


def aggregate(scores: Iterable[QueryScore | None]) -> Metrics:
    """La media de cada métrica sobre las consultas puntuadas; las None no cuentan."""
    valid = [score for score in scores if score is not None]
    if not valid:
        raise ValueError("No hay ninguna consulta con relevantes.")
    count = len(valid)
    return Metrics(
        queries=count,
        recall=sum(s.recall for s in valid) / count,
        recall_uncapped=sum(s.recall_uncapped for s in valid) / count,
        mrr=sum(s.reciprocal_rank for s in valid) / count,
    )


def percentile(values: Sequence[float], fraction: float) -> float:
    """Percentil por rango más cercano: el menor valor con al menos ``fraction`` por debajo."""
    if not values or not 0 < fraction <= 1:
        raise ValueError("Hacen falta valores y un percentil entre 0 y 1.")
    ordered = sorted(values)
    return ordered[math.ceil(fraction * len(ordered)) - 1]


# ------------------------------------------------------------------ base de datos


@dataclass(frozen=True, slots=True)
class Database:
    app_url: str
    migration_url: str

    def check_disposable(self) -> None:
        for url in (self.app_url, self.migration_url):
            parsed = make_url(to_async_url(url))
            if any(key.lower() in _DATABASE_PARAMS for key in parsed.query):
                msg = (
                    "la URL no puede elegir la base de datos con parámetros "
                    f"({', '.join(sorted(_DATABASE_PARAMS))}): solo con su ruta."
                )
                raise MeasureError(msg)
            name = parsed.database or ""
            if DISPOSABLE_MARK not in name:
                msg = (
                    f"la base de datos tiene que llevar «{DISPOSABLE_MARK}» en el nombre: "
                    "esta herramienta la vacía."
                )
                raise MeasureError(msg)
        if (
            make_url(to_async_url(self.app_url)).database
            != make_url(to_async_url(self.migration_url)).database
        ):
            raise MeasureError("las dos URL tienen que ser de la misma base de datos.")


def _alembic(connection: Connection, upgrade: bool) -> None:  # noqa: FBT001
    config = Config(str(ALEMBIC_INI))
    config.attributes["connection"] = connection
    config.attributes["configure_logger"] = False
    if upgrade:
        command.upgrade(config, "head")
    else:
        command.downgrade(config, "base")


async def check_connected_database(connection: AsyncConnection, expected: str) -> None:
    """La base de datos a la que se ha conectado de verdad es la desechable de la URL.

    Segunda defensa de ``check_disposable`` (S5-06): mira lo que dice el
    servidor, no la URL, antes de vaciar nada.
    """
    actual = (await connection.execute(text("SELECT current_database()"))).scalar_one()
    if actual != expected or DISPOSABLE_MARK not in actual:
        msg = (
            f"conectado a una base de datos distinta de la pedida, o sin «{DISPOSABLE_MARK}» "
            "en el nombre: no se vacía."
        )
        raise MeasureError(msg)


async def reset_schema(database: Database) -> None:
    """Deja la base de datos vacía y en la última migración, con el rol propietario."""
    url = make_url(to_async_url(database.migration_url))
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        for upgrade in (False, True):
            async with engine.begin() as connection:
                await check_connected_database(connection, url.database or "")
                await connection.run_sync(_alembic, upgrade)
    finally:
        await engine.dispose()


async def _create_account(factory: SqlAlchemyUnitOfWorkFactory, clock: SystemClock) -> TenantId:
    tenant_id = TenantId(uuid4())
    async with factory() as uow:
        await uow.set_tenant(tenant_id)
        await uow.accounts.add_tenant(
            Tenant(
                id=tenant_id,
                name=None,
                kind=TenantKind.STANDARD,
                parent_tenant_id=None,
                created_at=clock.now(),
            )
        )
        await uow.commit()
    return tenant_id


_TENANT = text("SELECT set_config('app.tenant_id', :tenant_id, true)")
# Los documentos con fragmentos, por su factura o su presupuesto, como el adaptador.
_FILENAMES = text(
    "SELECT d.id, d.filename FROM source_documents d "
    "WHERE d.tenant_id = :tenant_id AND EXISTS ("
    "SELECT 1 FROM chunks c "
    "LEFT JOIN historical_invoices hi ON hi.tenant_id = c.tenant_id "
    "AND hi.id = c.historical_invoice_id "
    "LEFT JOIN historical_quotes hq ON hq.tenant_id = c.tenant_id "
    "AND hq.id = c.historical_quote_id "
    "WHERE c.tenant_id = d.tenant_id "
    "AND COALESCE(hi.source_document_id, hq.source_document_id) = d.id)"
)
_COUNTS = text(
    "SELECT (SELECT count(*) FROM chunks WHERE tenant_id = :tenant_id) AS chunks, "
    "(SELECT count(*) FROM chunk_embeddings WHERE tenant_id = :tenant_id "
    "AND model = :model) AS vectors"
)


@dataclass(frozen=True, slots=True)
class LoadedDemo:
    trade: Trade
    tenant_id: TenantId
    documents: Mapping[SourceDocumentId, str]
    chunks: int
    vectors: int
    index_seconds: float


async def load_demo(
    engine: AsyncEngine,
    trade: Trade,
    embeddings: EmbeddingPort | None,
    uploads: Path,
    seed: int,
) -> LoadedDemo:
    """Carga la demo del profesional en una cuenta nueva y la indexa; comprueba el índice."""
    clock = SystemClock()
    factory = SqlAlchemyUnitOfWorkFactory(engine)
    await seed_demo.check_role(seed_demo.SqlDatabase(engine))
    parent = await _create_account(factory, clock)
    loaded = await seed_demo.seed_demo(
        factory,
        clock,
        account=parent,
        trade=trade,
        seed=seed,
        history=seed_demo.demo_history(trade, seed, clock, with_offers=False),
        storage=LocalFileStorage(uploads),
    )
    tenant_id = loaded.demo_tenant_id
    started = time.perf_counter()
    report = await ReindexAccount(factory, IndexHistoricalDocument(factory, embeddings)).execute(
        tenant_id
    )
    index_seconds = time.perf_counter() - started
    if report.vector_failures or (embeddings is not None and report.without_vectors):
        raise MeasureError("el modelo de embeddings ha fallado al indexar la demo.")
    async with engine.connect() as conn, conn.begin():
        await conn.execute(_TENANT, {"tenant_id": str(tenant_id)})
        rows = (await conn.execute(_FILENAMES, {"tenant_id": tenant_id})).all()
        model_id = "" if embeddings is None else embeddings.model.id
        counts = (await conn.execute(_COUNTS, {"tenant_id": tenant_id, "model": model_id})).one()
    documents = {SourceDocumentId(row.id): _stable_id(trade, row.filename) for row in rows}
    expected = {key for key, doc in corpus(seed).items() if doc.trade is trade}
    if set(documents.values()) != expected:
        msg = f"la demo indexada de {trade.value} no son las facturas aprobadas del dataset."
        raise MeasureError(msg)
    if embeddings is not None and counts.vectors != counts.chunks:
        raise MeasureError("hay fragmentos sin vector del modelo.")
    return LoadedDemo(
        trade=trade,
        tenant_id=tenant_id,
        documents=documents,
        chunks=counts.chunks,
        vectors=counts.vectors,
        index_seconds=index_seconds,
    )


def _stable_id(trade: Trade, filename: str) -> str:
    stem = filename.removesuffix(".pdf")
    return f"{trade.value}/{stem}"


# ------------------------------------------------------------------ las tres búsquedas


@dataclass(frozen=True, slots=True)
class QueryRun:
    """Los documentos de cada modo, en orden, y lo que ha tardado ``SearchPort``."""

    ranked: Mapping[str, tuple[str, ...]]
    # Documentos de la híbrida que solo trae la lista de vectores.
    vector_only_hits: int
    hybrid_ms: float | None
    text_ms: float
    embed_ms: float | None
    # Lo que decide el umbral de «no hay datos» (hueco 22): de cada documento
    # de la híbrida, si coincide por texto y su similitud coseno.
    hybrid_evidence: tuple["HitEvidence", ...] = ()


async def run_query(
    engine: AsyncEngine,
    demo: LoadedDemo,
    query: Query,
    embeddings: EmbeddingPort | None,
) -> QueryRun:
    search_query = SearchQuery(text=query.text, limit=CUTOFF)

    def stable(document: SearchedDocumentId) -> str:
        found = demo.documents.get(SourceDocumentId(document))
        if found is None:
            msg = f"la búsqueda ha devuelto un documento ajeno a la demo de {demo.trade.value}."
            raise MeasureError(msg)
        return found

    started = time.perf_counter()
    text_result = await HybridPostgresSearch(engine, None).search(demo.tenant_id, search_query)
    text_ms = (time.perf_counter() - started) * 1000
    if text_result.mode is not SearchMode.TEXT_ONLY:
        raise MeasureError("la búsqueda sin modelo no ha ido solo por texto.")
    ranked = {Mode.TEXT: tuple(stable(hit.document_id) for hit in text_result.hits)}

    vector: Vector | None = None
    hybrid_ms = embed_ms = None
    vector_only_hits = 0
    evidence: tuple[HitEvidence, ...] = ()
    if embeddings is not None:
        started = time.perf_counter()
        hybrid = await HybridPostgresSearch(engine, embeddings).search(demo.tenant_id, search_query)
        hybrid_ms = (time.perf_counter() - started) * 1000
        if hybrid.mode is not SearchMode.HYBRID:
            raise MeasureError("la búsqueda híbrida ha caído a solo texto: el modelo ha fallado.")
        ranked[Mode.HYBRID] = tuple(stable(hit.document_id) for hit in hybrid.hits)
        vector_only_hits = sum(hit.text_rank is None for hit in hybrid.hits)
        evidence = tuple(HitEvidence.of(stable(hit.document_id), hit) for hit in hybrid.hits)
        started = time.perf_counter()
        vector = await embeddings.embed_query(query.text)
        embed_ms = (time.perf_counter() - started) * 1000

    lists = await HybridPostgresSearch(engine, embeddings).candidate_lists(
        demo.tenant_id, search_query, vector
    )
    _same(fuse(lists.text, [], limit=CUTOFF), ranked[Mode.TEXT], stable, "solo texto")
    if embeddings is not None:
        _same(
            fuse(lists.text, lists.vector, limit=CUTOFF),
            ranked[Mode.HYBRID],
            stable,
            "híbrida",
        )
        ranked[Mode.VECTOR] = tuple(
            stable(document.document_id) for document in fuse([], lists.vector, limit=CUTOFF)
        )
    return QueryRun(
        ranked=ranked,
        vector_only_hits=vector_only_hits,
        hybrid_ms=hybrid_ms,
        text_ms=text_ms,
        embed_ms=embed_ms,
        hybrid_evidence=evidence,
    )


def _same(
    fused: Sequence[FusedDocument],
    expected: Sequence[str],
    stable: Callable[[SearchedDocumentId], str],
    mode: str,
) -> None:
    got = tuple(stable(document.document_id) for document in fused)
    if got != tuple(expected):
        msg = f"el arnés no reproduce la búsqueda {mode} de SearchPort: la medida no es fiable."
        raise MeasureError(msg)


# ------------------------------------------------------------------ umbral de «no hay datos»

# Umbrales que se barren (hueco 22): de 0,10 a 0,60 de similitud coseno, de 0,01 en
# 0,01. Con jina, por encima de 0,51 ya no cambia nada en desarrollo (§7.6 de docs/04).
SWEEP_THRESHOLDS: Final = tuple(round(0.10 + step / 100, 2) for step in range(51))
# Margen bajo la paráfrasis buena más floja que solo llega por vectores: el
# umbral no se pone justo en ella, que sería ajustarlo a estas consultas.
THRESHOLD_MARGIN: Final = 0.02


@dataclass(frozen=True, slots=True)
class HitEvidence:
    """Un documento de la híbrida con lo que mira ``is_relevant``, sin texto de la demo."""

    document: str
    hit: SearchHit

    @classmethod
    def of(cls, document: str, hit: SearchHit) -> "HitEvidence":
        return cls(document=document, hit=hit)

    @property
    def by_text(self) -> bool:
        return self.hit.text_rank is not None

    @property
    def similarity(self) -> float | None:
        return self.hit.vector_similarity


def kept_documents(evidence: Sequence[HitEvidence], threshold: float | None) -> tuple[str, ...]:
    """Los documentos que devolvería ``buscar_trabajos_similares`` con ese umbral, en su orden."""
    return tuple(item.document for item in evidence if is_relevant(item.hit, threshold))


def threshold_sweep(
    queries: Sequence[Query], runs: Sequence[QueryRun], thresholds: Iterable[float | None]
) -> list[dict[str, Any]]:
    """Para cada umbral: recall@5, relevantes perdidos y consultas que quedan sin resultados.

    Filtrar no rellena el top 5 con otros documentos (la herramienta tampoco):
    el recall solo puede bajar. ``sin_relevantes_vacias`` son las consultas sin
    relevantes a las que la herramienta respondería «no hay ninguno parecido»,
    que es lo correcto (RF-CO-06); ``con_relevantes_vacias``, las que se
    quedarían sin nada teniendo relevantes.
    """
    rows = []
    for threshold in thresholds:
        scores = []
        lost = empty_ok = empty_bad = 0
        for query, run in zip(queries, runs, strict=True):
            kept = kept_documents(run.hybrid_evidence, threshold)
            if not query.relevant:
                empty_ok += not kept
                continue
            empty_bad += not kept
            before = set(run.ranked[Mode.HYBRID][:CUTOFF]) & query.relevant
            lost += len(before - set(kept))
            scores.append(score_query(query.relevant, kept))
        metrics = aggregate(scores)
        rows.append(
            {
                "umbral": threshold,
                "recall_at_5": round(metrics.recall, 4),
                "mrr_at_5": round(metrics.mrr, 4),
                "relevantes_perdidos": lost,
                "sin_relevantes_vacias": empty_ok,
                "con_relevantes_vacias": empty_bad,
            }
        )
    return rows


def threshold_evidence(queries: Sequence[Query], runs: Sequence[QueryRun]) -> dict[str, Any]:
    """Lo que acota el umbral, consulta a consulta, y el umbral que sale de la regla.

    - **Paráfrasis que no se pueden perder:** cada relevante del top 5 que solo
      llega por vectores, con su similitud. El umbral tiene que quedar por debajo
      de la más floja.
    - **Consultas sin relevantes:** la similitud más alta de lo que llega solo
      por vectores y si algo coincide por texto (eso no lo quita ningún umbral).

    Regla, fijada antes de medir: la similitud de la paráfrasis buena más floja
    menos ``THRESHOLD_MARGIN``, redondeada hacia abajo a la centésima.
    """
    floor_hits: list[dict[str, Any]] = []
    no_relevant = []
    for query, run in zip(queries, runs, strict=True):
        if query.relevant:
            floor_hits.extend(
                {"consulta": query.id, "documento": item.document, "similitud": item.similarity}
                for item in run.hybrid_evidence
                if item.document in query.relevant
                and not item.by_text
                and item.similarity is not None
            )
            continue
        vector_only = [
            item.similarity
            for item in run.hybrid_evidence
            if not item.by_text and item.similarity is not None
        ]
        no_relevant.append(
            {
                "consulta": query.id,
                "documentos": len(run.hybrid_evidence),
                "por_texto": sum(item.by_text for item in run.hybrid_evidence),
                "similitud_maxima_solo_vectores": (
                    round(max(vector_only), 4) if vector_only else None
                ),
            }
        )
    floor = min((hit["similitud"] for hit in floor_hits), default=None)
    proposed = None if floor is None else math.floor((floor - THRESHOLD_MARGIN) * 100 + 1e-9) / 100
    return {
        "regla": f"similitud de la paráfrasis buena más floja − {THRESHOLD_MARGIN}, hacia abajo",
        "parafrasis_solo_vectores": sorted(
            ({**hit, "similitud": round(hit["similitud"], 4)} for hit in floor_hits),
            key=lambda hit: hit["similitud"],
        ),
        "similitud_minima_relevante_solo_vectores": None if floor is None else round(floor, 4),
        "umbral_propuesto": proposed,
        "sin_relevantes": no_relevant,
    }


# ------------------------------------------------------------------ la medida


@dataclass(frozen=True, slots=True)
class Options:
    database: Database
    model: str | None
    models_dir: Path
    split: Split
    repeat: int
    output: Path | None


def dataset_file(split: Split) -> Path:
    """Desarrollo en ``queries.json``; prueba en ``queries-test.json``, solo al medirla."""
    return TEST_QUERIES_FILE if split is Split.TEST else QUERIES_FILE


async def measure(options: Options) -> dict[str, Any]:
    dataset = load_dataset(dataset_file(options.split))
    problems = check(dataset)
    if problems:
        raise MeasureError(
            "evals/retrieval no casa con el generador; ejecuta tools/retrieval_dataset.py --check."
        )
    queries = dataset.split(options.split)
    if not queries:
        msg = f"no hay consultas de {options.split.value} en su fichero."
        raise MeasureError(msg)
    embeddings = (
        None
        if options.model is None
        # Sin el tiempo máximo de la api (S5-04): medir no puede caer a solo texto.
        else LocalEmbeddings.from_pinned(options.model, options.models_dir, query_timeout=60.0)
    )
    options.database.check_disposable()
    await reset_schema(options.database)
    engine = create_engine(options.database.app_url, pool_size=2, max_overflow=0)
    try:
        with tempfile.TemporaryDirectory(prefix="kapataz-medir-") as uploads:
            demos = {
                trade: await load_demo(engine, trade, embeddings, Path(uploads), dataset.seed)
                for trade in Trade
            }
        runs = await _run_all(engine, demos, queries, embeddings, options.repeat)
    finally:
        await engine.dispose()
    return _report(dataset, queries, demos, runs, embeddings, options)


async def _run_all(
    engine: AsyncEngine,
    demos: Mapping[Trade, LoadedDemo],
    queries: Sequence[Query],
    embeddings: EmbeddingPort | None,
    repeat: int,
) -> list[list[QueryRun]]:
    """Cada repetición, todas las consultas; falla si una ordenación cambia entre repeticiones."""
    repetitions = [
        [await run_query(engine, demos[q.trade], q, embeddings) for q in queries]
        for _ in range(repeat)
    ]
    first = [run.ranked for run in repetitions[0]]
    for other in repetitions[1:]:
        if [run.ranked for run in other] != first:
            raise MeasureError("dos repeticiones han dado resultados distintos.")
    return repetitions


def _report(
    dataset: Dataset,
    queries: Sequence[Query],
    demos: Mapping[Trade, LoadedDemo],
    repetitions: list[list[QueryRun]],
    embeddings: EmbeddingPort | None,
    options: Options,
) -> dict[str, Any]:
    runs = repetitions[0]
    modes = [m for m in MODES if m in runs[0].ranked]
    scores = {
        mode: [
            score_query(q.relevant, run.ranked[mode]) for q, run in zip(queries, runs, strict=True)
        ]
        for mode in modes
    }
    metrics = {mode: _metrics_dict(aggregate(scores[mode])) for mode in modes}
    by_kind = {
        kind.value: {
            mode: _metrics_dict(
                aggregate(s for q, s in zip(queries, scores[mode], strict=True) if q.kind is kind)
            )
            for mode in modes
        }
        for kind in QueryKind
        if kind is not QueryKind.NO_RELEVANT and any(q.kind is kind for q in queries)
    }
    model = None if embeddings is None else embeddings.model
    return {
        "evaluation": "4.3",
        "date": SystemClock().now().isoformat(timespec="seconds"),
        "commit": _commit(),
        "environment": (
            f"{platform.system()} {platform.release()}, Python {platform.python_version()}"
        ),
        "dataset": {
            "path": dataset_file(options.split).relative_to(REPO_ROOT).as_posix(),
            "sha256": dataset.sha256,
            "seed": dataset.seed,
            "extraction_dataset_sha256": dataset.extraction_dataset_sha256,
            "split": options.split.value,
            "queries": len(queries),
            "with_relevant": sum(bool(q.relevant) for q in queries),
        },
        "model": None if model is None else {"id": model.id, "dimension": model.dimension},
        "rrf_k": RRF_K,
        "cutoff": CUTOFF,
        "repetitions": len(repetitions),
        "index": {
            trade.value: {
                "documents": len(demo.documents),
                "chunks": demo.chunks,
                "vectors": demo.vectors,
                "host_index_seconds": round(demo.index_seconds, 2),
            }
            for trade, demo in demos.items()
        },
        "metrics": metrics,
        "metrics_by_kind": by_kind,
        "latency_ms": _latencies(repetitions),
        # El umbral de «no hay datos» solo se calibra con las de desarrollo (hueco 22).
        "no_data_threshold": (
            {
                **threshold_evidence(queries, runs),
                "barrido": threshold_sweep(queries, runs, (None, *SWEEP_THRESHOLDS)),
            }
            if embeddings is not None and options.split is Split.DEV
            else None
        ),
        "no_relevant_review": [
            {
                "id": q.id,
                "trade": q.trade.value,
                "text": q.text,
                "returned": {mode: len(run.ranked[mode]) for mode in modes},
                "hybrid_vector_only_hits": run.vector_only_hits,
            }
            for q, run in zip(queries, runs, strict=True)
            if not q.relevant
        ],
        "queries": [
            {
                "id": q.id,
                "split": q.split.value,
                "trade": q.trade.value,
                "kind": q.kind.value,
                "text": q.text,
                "relevant": sorted(q.relevant),
                "ranked": {mode: list(run.ranked[mode]) for mode in modes},
                "scores": {
                    mode: None if (s := scores[mode][index]) is None else _score_dict(s)
                    for mode in modes
                },
            }
            for index, (q, run) in enumerate(zip(queries, runs, strict=True))
        ],
    }


def _metrics_dict(metrics: Metrics) -> dict[str, Any]:
    return {
        "queries": metrics.queries,
        "recall_at_5": round(metrics.recall, 4),
        "recall_at_5_uncapped": round(metrics.recall_uncapped, 4),
        "mrr_at_5": round(metrics.mrr, 4),
    }


def _score_dict(score: QueryScore) -> dict[str, float]:
    return {
        "recall_at_5": round(score.recall, 4),
        "recall_at_5_uncapped": round(score.recall_uncapped, 4),
        "reciprocal_rank": round(score.reciprocal_rank, 4),
    }


def _latencies(repetitions: list[list[QueryRun]]) -> dict[str, Any]:
    runs = [run for repetition in repetitions for run in repetition]
    result: dict[str, Any] = {}
    series = {
        "hybrid_search": [r.hybrid_ms for r in runs if r.hybrid_ms is not None],
        "text_search": [r.text_ms for r in runs],
        "query_embedding": [r.embed_ms for r in runs if r.embed_ms is not None],
    }
    for name, values in series.items():
        if values:
            result[name] = {
                "samples": len(values),
                "p50": round(percentile(values, 0.5), 1),
                "p95": round(percentile(values, 0.95), 1),
                "max": round(max(values), 1),
            }
    return result


def _commit() -> str:
    """SHA corto del commit y si hay cambios sin confirmar (docs/04 §5)."""
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
            cwd=REPO_ROOT,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain"],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
            cwd=REPO_ROOT,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "desconocido"
    return f"{sha}-dirty" if dirty else sha


# ------------------------------------------------------------------ salida


_LABELS: Final = {
    Mode.HYBRID: f"Híbrida (RRF, k = {RRF_K})",
    Mode.TEXT: "Solo texto",
    Mode.VECTOR: "Solo vectores",
}


def print_report(report: dict[str, Any]) -> None:
    model = report["model"]
    dataset = report["dataset"]
    print(f"Modelo: {'ninguno (solo texto)' if model is None else model['id']}", end="")
    print("" if model is None else f", dimensión {model['dimension']}")
    print(
        f"Partición: {dataset['split']} · {dataset['queries']} consultas, "
        f"{dataset['with_relevant']} con relevantes · repeticiones: {report['repetitions']}"
    )
    print(f"{'Modo':<24} {'n':>3} {'recall@5':>9} {'sin capar':>10} {'MRR@5':>7}")
    for mode, metrics in report["metrics"].items():
        print(
            f"{_LABELS[mode]:<24} {metrics['queries']:>3} {metrics['recall_at_5']:>9.4f} "
            f"{metrics['recall_at_5_uncapped']:>10.4f} {metrics['mrr_at_5']:>7.4f}"
        )
    print("Por tipo de consulta (recall@5 capado):")
    for kind, modes in report["metrics_by_kind"].items():
        cells = "  ".join(f"{mode}={m['recall_at_5']:.3f}" for mode, m in modes.items())
        print(f"  {kind:<20} {cells}")
    for name, latency in report["latency_ms"].items():
        print(
            f"Latencia {name}: p50 {latency['p50']} ms, p95 {latency['p95']} ms, "
            f"máx. {latency['max']} ms ({latency['samples']} medidas)"
        )
    for trade, index in report["index"].items():
        print(
            f"Índice {trade}: {index['documents']} documentos, {index['chunks']} fragmentos, "
            f"{index['vectors']} vectores; indexado en el anfitrión "
            f"{index['host_index_seconds']} s (orientativo)"
        )
    print("Consultas con fallos (híbrida, o solo texto sin modelo):")
    main_mode = Mode.HYBRID if model is not None else Mode.TEXT
    for query in report["queries"]:
        score = query["scores"][main_mode]
        if score is not None and score["recall_at_5"] < 1:
            print(
                f"  {query['id']} ({query['split']}, {query['kind']}) recall {score['recall_at_5']}"
                f" RR {score['reciprocal_rank']}: {query['text']}"
            )
    print("Consultas sin relevantes (documentos devueltos por modo):")
    for item in report["no_relevant_review"]:
        print(
            f"  {item['id']} {item['trade']}: {item['returned']}, "
            f"solo por vectores en la híbrida: {item['hybrid_vector_only_hits']} · {item['text']}"
        )
    threshold = report.get("no_data_threshold")
    if threshold is not None:
        print(
            "Umbral de «no hay datos» (hueco 22): paráfrasis buena más floja solo por vectores "
            f"{threshold['similitud_minima_relevante_solo_vectores']}, "
            f"umbral propuesto {threshold['umbral_propuesto']}"
        )
        print(f"  {'umbral':>7} {'recall@5':>9} {'perdidos':>9} {'sin rel. vacías':>16}")
        for row in threshold["barrido"]:
            label = "ninguno" if row["umbral"] is None else f"{row['umbral']:.2f}"
            print(
                f"  {label:>7} {row['recall_at_5']:>9.4f} {row['relevantes_perdidos']:>9} "
                f"{row['sin_relevantes_vacias']:>16}"
            )


def _output_path(report: dict[str, Any], output: Path | None) -> Path:
    if output is not None:
        return output
    model = report["model"]
    name = "solo-texto" if model is None else model["id"].split("@")[0].split("/")[-1]
    stamp = report["date"][:16].replace(":", "").replace("-", "").replace("T", "-")
    return RESULTS_DIR / f"{report['dataset']['split']}-{name}-{stamp}.json"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="measure_retrieval",
        description="Mide la recuperación sobre la demo sintética (docs/04 §4.3).",
    )
    parser.add_argument("--database-url", required=True, help="rol de la app (kapataz_app)")
    parser.add_argument("--migration-url", required=True, help="rol propietario (kapataz_owner)")
    parser.add_argument(
        "--model",
        required=True,
        action="append",
        help=(
            f"nombre del modelo en pinned_models.toml, o «{NO_MODEL}» para solo texto; "
            "se repite para medir varios, uno detrás de otro"
        ),
    )
    parser.add_argument("--models-dir", type=Path, default=MODELS_DIR)
    parser.add_argument(
        "--split",
        choices=[split.value for split in Split],
        default=Split.DEV.value,
        help="desarrollo (queries.json) o prueba (queries-test.json, con --final)",
    )
    parser.add_argument(
        "--final",
        action="store_true",
        help="obligatorio para medir las de prueba: solo se miden al final (docs/04 §4.3)",
    )
    parser.add_argument("--repeat", type=int, default=2)
    parser.add_argument("--json", type=Path, help="dónde escribir el JSON de resultados")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    split = Split(args.split)
    if split is Split.TEST and not args.final:
        sys.stderr.write(
            "Las consultas de prueba solo se miden al final, una vez: añade --final.\n"
        )
        return EXIT_ERROR
    if args.repeat < 1:
        sys.stderr.write("--repeat es al menos 1.\n")
        return EXIT_ERROR
    if args.json is not None and len(args.model) > 1:
        sys.stderr.write("--json solo vale con un modelo; con varios, van a results/.\n")
        return EXIT_ERROR
    for model in args.model:
        options = Options(
            database=Database(app_url=args.database_url, migration_url=args.migration_url),
            model=None if model == NO_MODEL else model,
            models_dir=args.models_dir,
            split=split,
            repeat=args.repeat,
            output=args.json,
        )
        try:
            report = asyncio.run(measure(options))
        except (MeasureError, ValueError) as error:
            sys.stderr.write(f"No se ha medido {model}: {error}\n")
            return EXIT_ERROR
        print_report(report)
        path = _output_path(report, options.output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Resultados: {path}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
