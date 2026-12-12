"""Independent, versioned, read-only data API for the Fusion Atlas Agent."""
from __future__ import annotations

import os
import json
import logging
import re
import secrets
import sqlite3
from contextlib import closing
import subprocess
import time
import uuid
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from analysis_sandbox import AnalysisSandbox, SandboxViolation
from nl2sql.executor import NL2SQLExecutionError, ReadOnlySQLExecutor
from nl2sql.validator import SQLValidationError, SQLValidator
from .repository import METHODOLOGY, QueryTimeoutError, ReadOnlyRepository
from rag.neo4j_retriever import Neo4jRAGRetriever, RAGConfigurationError
from .semantic_audit import write_audit_event
from literature_corpus_metrics import corpus_metrics
from .semantic_catalog import (
    SEMANTIC_CATALOG_VERSION as PLAN_CATALOG_VERSION,
    CatalogError,
    catalog_document,
    validate_aggregate_plan,
)


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATABASE = ROOT / "analysis" / "database" / "fusion_longread_core.sqlite"
DEFAULT_DAILY_LITERATURE_DATABASE = ROOT / "results" / "literature-daily" / "daily_updates.sqlite"
NORMAL_STATES = {
    "DETECTED_EXACT_ISOFORM", "RELATED_EVIDENCE_ONLY",
    "NOT_DETECTED_IN_TESTED_NORMAL_DATA", "UNTESTED",
}
LOGGER = logging.getLogger("fusion_data_api")
LOGGER.setLevel(logging.INFO)

_PUBLICATION_DATE = re.compile(
    r"^(?P<year>\d{4})(?:[-/ ](?P<month>\d{1,2}|[A-Za-z]{3,9})(?:[-/ ](?P<day>\d{1,2}))?)?$"
)
_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_FUSION_EVENT = re.compile(
    r"(?<![A-Za-z0-9])(?P<left>[A-Z][A-Z0-9]{1,15})\s*(?:::|--|[-–])\s*"
    r"(?P<right>[A-Z][A-Z0-9]{1,15})(?![A-Za-z0-9])"
)
_NON_GENE_FUSION_TERMS = {
    "RT", "PCR", "QPCR", "RNA", "DNA", "MRNA", "CDNA", "NGS", "FISH", "FFPE",
    "CFDNA", "CFRNA", "CTDNA", "CTRNA", "WGS", "WES", "RTPCR", "DDPCR",
}
# These are conventional hyphenated assay, cell-line, subtype, or protein-variant
# labels.  They can occur close to a genuine fusion elsewhere in an abstract, so a
# nearby fusion keyword alone is not sufficient to disambiguate them.
_NON_FUSION_GENE_PAIRS = {
    ("MDA", "MB"),       # MDA-MB cell-line family
    ("SDS", "PAGE"),     # electrophoresis assay
    ("TCGA", "BRCA"),    # cohort / disease abbreviation
    ("FLT3", "ITD"),     # internal tandem duplication, not a fusion
    ("HER2", "BC"),      # HER2-positive breast-cancer abbreviation
    ("BCR", "ABLP210"),  # BCR-ABL p210 protein-form notation
}
_FUSION_CONTEXT = re.compile(
    r"\b(?:fusion|fusions|fusion\s+gene|fusion\s+transcript|chimeric|"
    r"rearrang(?:ement|ed|ements)?|translocat(?:ion|ed|ions)?)\b|融合|嵌合",
    re.IGNORECASE,
)
SEMANTIC_QUERY_CATALOG_VERSION = PLAN_CATALOG_VERSION
_BREAST_CANCER_TERMS = (
    "breast cancer", "breast carcinoma", "mammary carcinoma",
    "乳腺癌", "乳腺肿瘤", "乳腺肿癌",
)


def normalize_publication_date(value: Any) -> str:
    """Normalize partial PubMed publication dates for a stable chronological ordering."""
    match = _PUBLICATION_DATE.fullmatch(str(value or "").strip())
    if not match:
        return "0000-00-00"
    year = int(match.group("year"))
    month_value = match.group("month")
    if month_value is None:
        month = 1
    elif month_value.isdigit():
        month = int(month_value)
    else:
        month = _MONTHS.get(month_value.lower(), 0)
    day = int(match.group("day") or 1)
    if not 1 <= month <= 12 or not 1 <= day <= 31:
        return "0000-00-00"
    return f"{year:04d}-{month:02d}-{day:02d}"


def first_fusion_event(*texts: Any) -> tuple[str, str] | None:
    """Return the first explicit directional gene pair mentioned in supplied text."""
    for text in texts:
        for match in _FUSION_EVENT.finditer(str(text or "")):
            left, right = match.group("left"), match.group("right")
            if left not in _NON_GENE_FUSION_TERMS and right not in _NON_GENE_FUSION_TERMS:
                return left, right
    return None


def explicit_fusion_events(*texts: Any) -> list[tuple[str, str]]:
    """Return literal gene-pair strings with nearby fusion-specific language.

    A hyphen alone is ambiguous in biomedical prose: it also joins assay names,
    cell-line names, molecular subtypes, and co-mutated genes.  Disease-scoped
    literature inventories therefore require an explicit local fusion,
    rearrangement, translocation, or chimeric-RNA context.  The less restrictive
    ``first_fusion_event`` is deliberately retained for the separate "latest
    literal event" endpoint, whose evidence boundary is stated in its response.
    """
    events: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for text in texts:
        value = str(text or "")
        for match in _FUSION_EVENT.finditer(value):
            event = match.group("left"), match.group("right")
            context = value[max(0, match.start() - 120):min(len(value), match.end() + 120)]
            if (
                any(gene in _NON_GENE_FUSION_TERMS for gene in event)
                or event in _NON_FUSION_GENE_PAIRS
                or not _FUSION_CONTEXT.search(context)
                or event in seen
            ):
                continue
            seen.add(event)
            events.append(event)
    return events


class CompareRequest(BaseModel):
    isoform_ids: list[str] = Field(min_length=1, max_length=10)


class CellLineCompareRequest(BaseModel):
    cell_lines: list[str] = Field(min_length=2, max_length=5)


class NL2SQLRequest(BaseModel):
    sql: str = Field(min_length=1, max_length=12_000)
    parameters: list[str | int | float | bool | None] = Field(default_factory=list, max_length=100)


class SemanticAggregateRequest(BaseModel):
    entity_level: str = Field(pattern="^(gene_pair|breakpoint|isoform)$")
    group_by: list[str] = Field(default_factory=list, max_length=2)
    metrics: list[str] = Field(min_length=1, max_length=5)
    filters: dict[str, str | int | float] = Field(default_factory=dict)
    limit: int = Field(default=20, ge=1, le=100)


class SemanticQueryRequest(BaseModel):
    operations: list[str] = Field(min_length=1, max_length=3)


class SemanticPlanRequest(BaseModel):
    """A small typed DAG, never a model-written SQL/Cypher program."""
    data_release: str = Field(default="current", max_length=160)
    question_hash: str = Field(default="", max_length=128)
    replanned: bool = False
    run_source: str = Field(default="production", pattern="^(production|evaluation|test)$")
    evaluation_run_id: str | None = Field(default=None, max_length=128)
    steps: list[dict[str, Any]] = Field(min_length=1, max_length=4)


class SandboxedAnalysisRequest(BaseModel):
    program: str = Field(min_length=1, max_length=20_000)
    data: Any


class RAGSearchRequest(BaseModel):
    query: str = Field(min_length=3, max_length=2000)
    gene_pair_id: str | None = Field(default=None, max_length=120)
    top_k: int = Field(default=10, ge=1, le=20)


def envelope(data: Any, release: dict[str, Any], **metadata: Any) -> dict[str, Any]:
    return {
        "meta": {"api_version": "1.0.0", "data_release": release, **metadata},
        "data": data,
    }


def _parse_literature_date_bound(value: str | None, field: str) -> str | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"{field} must use YYYY-MM-DD") from exc


def create_app(
    repository: ReadOnlyRepository | None = None,
    internal_token: str | None = None,
    rag_retriever: Neo4jRAGRetriever | None = None,
    daily_literature_database: str | Path | None = None,
) -> FastAPI:
    repo = repository or ReadOnlyRepository(
        os.getenv("FUSION_DATABASE", str(DEFAULT_DATABASE)),
        # Declarative semantic plans can legitimately perform a grouped
        # DISTINCT aggregation over the represented call tables.  Ten seconds
        # is too short on the deployed read-only volume, while thirty seconds
        # remains a strict bounded read-only budget.
        float(os.getenv("DATA_API_QUERY_TIMEOUT", "30")),
        semantic_database=os.getenv("FUSION_SEMANTIC_DATABASE") or None,
        local_database=os.getenv("FUSION_LOCAL_DATABASE") or None,
    )
    token = os.getenv("DATA_API_TOKEN", "") if internal_token is None else internal_token
    application = FastAPI(
        title="Fusion Atlas Read-only Data API",
        version="1.0.0",
        docs_url=None,
        redoc_url=None,
    )
    application.state.repository = repo
    application.state.internal_token = token
    application.state.daily_literature_database = Path(
        daily_literature_database or os.getenv("LITERATURE_DAILY_DATABASE", str(DEFAULT_DAILY_LITERATURE_DATABASE))
    ).expanduser()
    application.state.readiness_cache = None
    application.state.atlas_counts_cache = None

    def atlas_counts_from_public_snapshot() -> tuple[dict[str, int], dict[str, Any], str]:
        """Read exact atlas counts from the deployed public export when available.

        The export is produced from the same immutable release as the explorer.
        It avoids repeated full-table SQLite counts over a network-mounted core
        database, which can otherwise cause a bounded semantic request to time
        out before its literature operation runs.  Missing or malformed exports
        retain the repository implementation as a compatibility fallback.
        """
        configured = os.getenv("FUSION_ATLAS_PUBLIC_JSON", "").strip()
        snapshot = Path(configured).expanduser() if configured else ROOT / "docs" / "data" / "fusion-atlas.json"
        try:
            stamp = snapshot.stat().st_mtime_ns
            cached = application.state.atlas_counts_cache
            if cached and cached[0] == snapshot and cached[1] == stamp:
                return cached[2], cached[3], "public_atlas_snapshot"
            payload = json.loads(snapshot.read_text(encoding="utf-8"))
            raw_counts = payload["counts"]
            counts = {
                "sample": int(raw_counts["samples"]),
                "gene_pair": int(raw_counts["genePairs"]),
                "breakpoint": int(raw_counts["breakpoints"]),
                "isoform": int(raw_counts["isoforms"]),
            }
            if any(value < 0 for value in counts.values()):
                raise ValueError("negative atlas count")
            metadata = payload.get("meta") or {}
            release = {
                "run_id": metadata.get("runId"),
                "created_at": metadata.get("exportedAt"),
                "schema_version": metadata.get("databaseSchema"),
            }
            application.state.atlas_counts_cache = (snapshot, stamp, counts, release)
            return counts, release, "public_atlas_snapshot"
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            result = repo.metadata(include_normal_evidence=False)
            return result["counts"], result["release"], "core_database_fallback"
    if rag_retriever is None and os.getenv("RAG_ENABLED", "false").lower() == "true":
        try:
            rag_retriever = Neo4jRAGRetriever.from_environment()
        except RAGConfigurationError as exc:
            LOGGER.error("rag_initialization_failed error=%s", exc)
    application.state.rag_retriever = rag_retriever

    async def authorize(x_internal_token: str | None = Header(default=None)) -> None:
        if token and (not x_internal_token or not secrets.compare_digest(token, x_internal_token)):
            raise HTTPException(status_code=401, detail="Invalid internal API token")

    @application.middleware("http")
    async def request_context(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))[:128]
        started = time.monotonic()
        response = await call_next(request)
        elapsed_ms = round((time.monotonic() - started) * 1000, 2)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Elapsed-Ms"] = str(elapsed_ms)
        response.headers["Cache-Control"] = "no-store"
        LOGGER.info(
            "request_id=%s method=%s path=%s status=%s elapsed_ms=%s",
            request_id, request.method, request.url.path, response.status_code, elapsed_ms,
        )
        return response

    @application.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException):
        codes = {401: "UNAUTHORIZED", 404: "NOT_FOUND", 422: "VALIDATION_ERROR", 503: "NOT_READY"}
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": codes.get(exc.status_code, "HTTP_ERROR"), "message": str(exc.detail)}},
            headers=exc.headers,
        )

    @application.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={"error": {"code": "VALIDATION_ERROR", "message": "Invalid request parameters", "details": exc.errors()}},
        )

    @application.exception_handler(QueryTimeoutError)
    async def timeout_error(_: Request, exc: QueryTimeoutError):
        return JSONResponse(status_code=503, content={"error": {"code": "QUERY_TIMEOUT", "message": str(exc)}})

    @application.exception_handler(sqlite3.DatabaseError)
    async def database_error(_: Request, __: sqlite3.DatabaseError):
        return JSONResponse(status_code=503, content={"error": {"code": "DATABASE_ERROR", "message": "Read-only database query failed"}})

    @application.exception_handler(SQLValidationError)
    @application.exception_handler(NL2SQLExecutionError)
    async def nl2sql_error(_: Request, __: Exception):
        return JSONResponse(status_code=422, content={"error": {"code": "UNSAFE_QUERY", "message": "The analytical query was rejected by the safety policy"}})

    @application.exception_handler(CatalogError)
    async def semantic_catalog_error(_: Request, exc: CatalogError):
        return JSONResponse(
            status_code=422,
            content={"error": exc.as_dict()},
        )

    @application.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "service": "fusion-data-api", "api_version": "1.0.0",
                "semantic_query_catalog_version": SEMANTIC_QUERY_CATALOG_VERSION,
                "semantic_query_operations": [
                    "atlas_counts", "latest_literature_fusion_event", "literature_gene_pairs",
                    "literature_breast_cancer_fusion_events",
                ],
                "rag_configured": application.state.rag_retriever is not None,
                "semantic_cache": repo.semantic_cache_metadata(),
                "local_core_cache": repo.local_core_cache_metadata()}

    @application.get("/api/v1/semantic-catalog")
    def semantic_catalog(_: None = Depends(authorize)) -> dict[str, Any]:
        """Expose the complete reviewed menu used by query-plan generation."""
        with repo.connect() as db:
            release = repo.release(db)
        return envelope(
            catalog_document(), release,
            execution="semantic_catalog",
            evidence_limits=[
                "Only catalog identifiers may be placed in a semantic plan.",
                "Metric definitions describe represented database observations, not population prevalence or causal evidence.",
            ],
        )

    @application.get("/api/ready")
    def ready(_: None = Depends(authorize)) -> dict[str, Any]:
        now = time.monotonic()
        cached = application.state.readiness_cache
        cache_seconds = max(0.0, float(os.getenv("DATA_API_READY_CACHE_SECONDS", "60")))
        if cached and now - cached[0] < cache_seconds:
            result = cached[1]
        else:
            result = repo.readiness()
            if result.get("ready"):
                application.state.readiness_cache = (now, result)
        if not result["ready"]:
            raise HTTPException(status_code=503, detail="Database is not ready")
        return result

    @application.get("/api/v1/metadata")
    def metadata(
        include_normal_evidence: bool = Query(default=False),
        _: None = Depends(authorize),
    ) -> dict[str, Any]:
        result = repo.metadata(include_normal_evidence=include_normal_evidence)
        return envelope(result, result["release"], evidence_limits=["Counts describe the current database release."])

    @application.get("/api/v1/fusions")
    def fusions(
        query: str = Query(default="", max_length=120),
        cancer: str = Query(default="", max_length=120),
        min_cell_lines: int = Query(default=0, ge=0),
        normal_status: str | None = Query(default=None),
        gene_type: str = Query(default="", max_length=40),
        limit: int = Query(default=10, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=100_000),
        _: None = Depends(authorize),
    ) -> dict[str, Any]:
        if normal_status and normal_status not in NORMAL_STATES:
            raise HTTPException(status_code=422, detail="Unsupported normal evidence status")
        allowed_gene_types = {"KINASE", "TRANSCRIPTION_FACTOR", "LNCRNA", "TUMOR_SUPPRESSOR", "ONCOGENE", "EPIGENETIC_MODIFIER"}
        if gene_type and gene_type.upper() not in allowed_gene_types:
            raise HTTPException(status_code=422, detail="Unsupported gene function type")
        rows, total, release = repo.search_fusions(query, cancer, min_cell_lines, normal_status, gene_type, limit, offset)
        return envelope(rows, release, pagination={"limit": limit, "offset": offset, "returned": len(rows), "total": total}, evidence_limits=["Absence from tested normal data does not prove cancer specificity."])

    @application.get("/api/v1/fusions/{gene_pair_id:path}")
    def fusion(gene_pair_id: str, _: None = Depends(authorize)) -> dict[str, Any]:
        result, release = repo.gene_pair(gene_pair_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Gene pair not found or fusion name is ambiguous")
        return envelope(result, release, entity_level="gene_pair")

    @application.get("/api/v1/rankings/isoforms")
    def rank_isoforms(
        metric: str = Query(default="cancer_cell_lines"),
        limit: int = Query(default=10, ge=1, le=100),
        _: None = Depends(authorize),
    ) -> dict[str, Any]:
        if metric != "cancer_cell_lines":
            raise HTTPException(status_code=422, detail="Unsupported isoform ranking metric")
        rows, release = repo.rank_isoforms_by_cancer_cell_lines(limit)
        return envelope(
            rows,
            release,
            ranking={
                "metric": metric,
                "direction": "descending",
                "cohort": "Cancer",
                "unit": "distinct_nonempty_cell_line",
                "tie_breakers": ["cancer_sample_count", "supporting_reads", "isoform_id"],
            },
            evidence_limits=[
                "This is an observational database ranking, not expression, prevalence, or clinical significance."
            ],
        )

    @application.get("/api/v1/rankings/entities")
    def rank_entities(
        entity_level: str = Query(), metric: str = Query(default="cancer_cell_lines"),
        limit: int = Query(default=10, ge=1, le=100), _: None = Depends(authorize),
    ) -> dict[str, Any]:
        try:
            rows, release = repo.rank_entities(entity_level, metric, limit)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return envelope(rows, release, ranking={"entity_level": entity_level, "metric": metric, "cohort": "Cancer"}, evidence_limits=["Observational recurrence and read support do not establish pathogenicity or clinical significance."])

    @application.get("/api/v1/landscape/cancers")
    def cancer_landscape(
        cancer: str = Query(default="", max_length=120),
        limit: int = Query(default=20, ge=1, le=100), _: None = Depends(authorize),
    ) -> dict[str, Any]:
        rows, release = repo.cancer_landscape(cancer, limit)
        return envelope(rows, release, scope="Cancer cohort", evidence_limits=["Counts reflect represented samples and cell lines, not population prevalence."])

    @application.get("/api/v1/genes/{gene}/partners")
    def gene_partners(gene: str, limit: int = Query(default=25, ge=1, le=100), _: None = Depends(authorize)) -> dict[str, Any]:
        try:
            rows, release = repo.gene_partners(gene, limit)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return envelope(rows, release, queried_gene=gene, evidence_limits=["Partner counts are direction-preserving database observations, not functional interaction evidence."])

    @application.get("/api/v1/cell-lines/{cell_line}/profile")
    def cell_line_profile(cell_line: str, limit: int = Query(default=25, ge=1, le=100), _: None = Depends(authorize)) -> dict[str, Any]:
        try:
            result, release = repo.cell_line_profile(cell_line, limit)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return envelope(result, release, queried_cell_line=cell_line, evidence_limits=["This profile describes represented samples, not all biological replicates or conditions."])

    @application.post("/api/v1/research/cell-lines/compare")
    def compare_cell_lines(body: CellLineCompareRequest, _: None = Depends(authorize)) -> dict[str, Any]:
        try:
            result, release = repo.compare_cell_lines(body.cell_lines)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return envelope(
            result, release, requested_cell_lines=body.cell_lines,
            evidence_limits=[
                "Comparisons cover represented cancer samples only; culture conditions and biological replicates may differ.",
                "Shared or unique observations do not establish mechanism, enrichment, or clinical significance.",
            ],
        )

    @application.get("/api/v1/research/gene-pairs/{gene_pair_id:path}/brief")
    def gene_pair_research_brief(gene_pair_id: str, _: None = Depends(authorize)) -> dict[str, Any]:
        result, release = repo.gene_pair_research_brief(gene_pair_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Gene pair not found")
        return envelope(
            result, release, entity_level="gene_pair",
            evidence_limits=[
                "This brief integrates observations in the current database release only.",
                "Observational breadth and completeness are not pathogenicity, oncogenicity, functional validation, or a clinical grade.",
                "Absence from tested normal data does not prove cancer specificity.",
            ],
        )

    @application.get("/api/v1/research/cancers/{cancer}/context")
    def cancer_context(
        cancer: str, limit: int = Query(default=10, ge=1, le=25), _: None = Depends(authorize)
    ) -> dict[str, Any]:
        try:
            result, release = repo.cancer_context(cancer, limit)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if result is None:
            raise HTTPException(status_code=404, detail="Cancer label not found")
        return envelope(
            result, release, queried_cancer=cancer,
            evidence_limits=[
                "Database-restricted means observed in only one represented cancer label in this release; it does not prove biological cancer specificity.",
                "Counts and rankings are not population prevalence or enrichment analyses.",
            ],
        )

    @application.get("/api/v1/graph/{entity_type}/{entity_id:path}")
    def graph_neighborhood(
        entity_type: str, entity_id: str,
        limit: int = Query(default=50, ge=1, le=100), _: None = Depends(authorize),
    ) -> dict[str, Any]:
        try:
            result, release = repo.graph_neighborhood(entity_type, entity_id, limit)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if result is None:
            raise HTTPException(status_code=404, detail="Graph entity not found")
        return envelope(
            result, release, graph_scope="bounded_fusion_isoform_evidence_graph",
            requested_edge_limit=limit,
            evidence_limits=[
                "Gene-pair neighborhoods expand at most two hops to represented breakpoint and isoform children; other entities remain one hop.",
                "The edge limit bounds relationships and neighborhood annotations; returned nodes are limited to endpoints of those edges.",
                "Graph edges represent database hierarchy, represented observations, or explicitly versioned external annotations.",
                "Graph connectivity is not causal, functional, pathogenic, or clinical evidence.",
                "Missing external annotations mean not imported or not represented, not a biological negative.",
            ],
        )

    @application.get("/api/v1/annotations/coverage")
    def annotation_coverage(_: None = Depends(authorize)) -> dict[str, Any]:
        result, release = repo.annotation_coverage()
        return envelope(
            result, release,
            evidence_limits=[
                "Coverage reports imported records and sources only.",
                "Zero coverage is not evidence that an annotation is biologically absent.",
            ],
        )

    @application.get("/api/v1/literature/{gene_pair_id:path}")
    def literature_mentions(
        gene_pair_id: str,
        limit: int = Query(default=25, ge=1, le=100),
        date_from: str | None = Query(default=None, max_length=10),
        date_to: str | None = Query(default=None, max_length=10),
        _: None = Depends(authorize),
    ) -> dict[str, Any]:
        # This legacy parameterized route is registered before the later static
        # daily-literature routes. Delegate explicitly so FastAPI does not treat
        # their fixed suffixes as literal gene-pair identifiers.
        if gene_pair_id == "latest-fusion-event":
            return latest_literature_fusion_event()
        if gene_pair_id == "corpus-metrics":
            return literature_corpus_metrics(date_from, date_to)
        result, release = repo.literature_mentions(gene_pair_id, limit)
        if result is None:
            raise HTTPException(status_code=404, detail="Gene pair not found")
        return envelope(
            result, release, entity_level="gene_pair",
            evidence_limits=[
                "LITERATURE_MENTION means that the fusion was mentioned in the source sentence; it is not proof of presence, mechanism, pathogenicity, or clinical actionability.",
                "AUTO_KEEP_MENTION records passed rule-based negation and uncertainty filtering but were not human reviewed.",
                "Coverage is restricted to imported sources, the configured query, the HGNC dictionary version, and core gene pairs represented in this database release.",
                "Per-record licence and provenance fields must be preserved when evidence is reused.",
            ],
        )

    @application.get("/api/v1/literature/corpus-metrics")
    def literature_corpus_metrics(
        date_from: str | None = Query(default=None, max_length=10),
        date_to: str | None = Query(default=None, max_length=10),
        _: None = Depends(authorize),
    ) -> dict[str, Any]:
        """Return the one canonical, paper-level daily-literature metric contract."""
        start = _parse_literature_date_bound(date_from, "date_from")
        end = _parse_literature_date_bound(date_to, "date_to")
        if start and end and start > end:
            raise HTTPException(status_code=422, detail="date_from must not be later than date_to")
        daily_database = application.state.daily_literature_database
        if not daily_database.is_file():
            raise HTTPException(status_code=503, detail="Daily literature database is unavailable")
        try:
            result = corpus_metrics(daily_database, date_from=start, date_to=end)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        retriever = application.state.rag_retriever
        if retriever is not None:
            try:
                result.update(retriever.literature_catalogue_metrics())
                result["catalogue_metrics_available"] = True
            except Exception as exc:
                LOGGER.exception("literature_catalogue_metrics_failed error=%s", type(exc).__name__)
                result["catalogue_metrics_available"] = False
        else:
            result["catalogue_metrics_available"] = False
        with repo.connect() as db:
            release = repo.release(db)
        return envelope(
            result, release, entity_level="daily_literature_corpus",
            evidence_limits=[
                "All totals, date ranges, and annual bars use the same canonical paper-level collection.",
                "Relevant status is automated screening, not manual curation or experimental evidence.",
                "Future-dated records and conflicting source-date metadata are reported separately in quality fields.",
                "Fusion, cancer, drug, and pathway totals use canonical source-grounded literature graph labels and exclude audit-only claims.",
            ],
        )
    @application.get("/api/v1/literature-gene-pairs")
    def literature_gene_pairs(
        limit: int = Query(default=100, ge=1, le=500),
        _: None = Depends(authorize),
    ) -> dict[str, Any]:
        result, release = repo.literature_gene_pairs(limit)
        return envelope(
            result, release, entity_level="gene_pair",
            evidence_limits=[
                "Counts describe imported literature annotations, not independent experiments.",
                "A gene pair absent from this list may still exist in literature outside the imported corpus.",
            ],
        )

    @application.get("/api/v1/literature-catalog/fusions")
    def literature_fusion_catalog(
        query: str = Query(default="", max_length=120),
        cancer: str = Query(default="", max_length=120),
        pathway: str = Query(default="", max_length=120),
        drug: str = Query(default="", max_length=120),
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=10_000),
        _: None = Depends(authorize),
    ) -> dict[str, Any]:
        """Browse normalized fusion entities collected from the literature graph.

        This catalogue intentionally does not join Atlas samples, breakpoints or
        isoforms.  Its fields are derived only from the source-grounded
        literature graph and preserve the literature/Atlas boundary.
        """
        retriever = application.state.rag_retriever
        if retriever is None:
            raise HTTPException(status_code=503, detail="Literature knowledge graph is not configured")
        try:
            result = retriever.literature_fusions(query, cancer, pathway, drug, limit, offset)
        except RAGConfigurationError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:
            # Keep the public response intentionally generic, but retain the
            # traceback in the private service log so an operational failure
            # can be distinguished from an empty literature catalogue.
            LOGGER.exception("literature_fusion_catalog_failed error=%s", type(exc).__name__)
            raise HTTPException(status_code=503, detail="Literature knowledge graph is unavailable") from exc
        with repo.connect() as db:
            release = repo.release(db)
        return envelope(
            result, release, entity_level="literature_fusion",
            workflow="bounded_literature_catalog",
            evidence_limits=[
                "This catalogue is literature-derived and does not represent long-read Atlas observations.",
                "Only non-audit, source-grounded claims contribute cancer, pathway and drug summaries.",
                "A pathway or drug association is evidence metadata, not a clinical recommendation or causal conclusion.",
            ],
        )

    @application.get("/api/v1/literature-catalog/fusions/{gene_pair_id:path}")
    def literature_fusion_profile(
        gene_pair_id: str,
        claim_query: str = Query(default="", max_length=160),
        claim_limit: int = Query(default=10, ge=1, le=50),
        claim_offset: int = Query(default=0, ge=0, le=100_000),
        article_limit: int = Query(default=10, ge=1, le=50),
        article_offset: int = Query(default=0, ge=0, le=100_000),
        _: None = Depends(authorize),
    ) -> dict[str, Any]:
        """Return evidence and articles for one normalized literature fusion."""
        retriever = application.state.rag_retriever
        if retriever is None:
            raise HTTPException(status_code=503, detail="Literature knowledge graph is not configured")
        try:
            result = retriever.literature_fusion_profile(
                gene_pair_id,
                claim_query=claim_query,
                claim_limit=claim_limit,
                claim_offset=claim_offset,
                article_limit=article_limit,
                article_offset=article_offset,
            )
        except RAGConfigurationError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:
            LOGGER.warning("literature_fusion_profile_failed error=%s", type(exc).__name__)
            raise HTTPException(status_code=503, detail="Literature knowledge graph is unavailable") from exc
        if result is None:
            raise HTTPException(status_code=404, detail="Literature fusion not found")
        with repo.connect() as db:
            release = repo.release(db)
        return envelope(
            result, release, entity_level="literature_fusion",
            workflow="bounded_literature_catalog",
            evidence_limits=[
                "Claims remain linked to their source articles and should be read in the returned evidence context.",
                "AUDIT_ONLY claims are not displayed as catalogue evidence.",
                "This literature profile is separate from the long-read Atlas and makes no claim of Atlas collection.",
            ],
        )

    @application.get("/api/v1/literature/latest-fusion-event")
    def latest_literature_fusion_event(_: None = Depends(authorize)) -> dict[str, Any]:
        """Return the newest relevant daily record containing an explicit fusion gene pair.

        The daily index is intentionally read separately from the core atlas.  This
        lets the response distinguish a literal literature mention from a pair that
        is already represented by a directional core-atlas observation.
        """
        daily_database = application.state.daily_literature_database
        if not daily_database.is_file():
            raise HTTPException(status_code=503, detail="Daily literature database is unavailable")
        uri = f"file:{daily_database.resolve().as_posix()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=2.0)) as daily:
            daily.row_factory = sqlite3.Row
            daily.execute("PRAGMA query_only=ON")
            rows = daily.execute(
                "SELECT pmid,doi,title,abstract,journal,publication_date,relevance_status "
                "FROM daily_paper WHERE relevance_status LIKE '%RELEVANT' "
                "ORDER BY COALESCE(publication_date,'' ) DESC, COALESCE(pmid,'') DESC LIMIT 20000"
            ).fetchall()
        candidates: list[dict[str, Any]] = []
        for row in rows:
            event = first_fusion_event(row["title"], row["abstract"])
            if event is None:
                continue
            normalized = normalize_publication_date(row["publication_date"])
            if normalized == "0000-00-00":
                continue
            candidate = dict(row)
            candidate["normalized_publication_date"] = normalized
            candidate["left_gene"], candidate["right_gene"] = event
            candidates.append(candidate)
        if not candidates:
            raise HTTPException(status_code=404, detail="No explicit fusion event found in the relevant daily literature index")
        selected = max(
            candidates,
            key=lambda candidate: (candidate["normalized_publication_date"], str(candidate.get("pmid") or "")),
        )
        gene_pair_id = f"{selected['left_gene']}|{selected['right_gene']}"
        with repo.connect() as db:
            atlas_pair = db.execute(
                "SELECT gene_pair_id,fusion_name FROM gene_pair WHERE gene_pair_id=? LIMIT 1",
                (gene_pair_id,),
            ).fetchone()
            release = repo.release(db)
        return envelope(
            {
                "article": {
                    key: selected[key] for key in (
                        "pmid", "doi", "title", "journal", "publication_date",
                        "normalized_publication_date", "relevance_status",
                    )
                },
                "fusion_event": {
                    "left_gene": selected["left_gene"], "right_gene": selected["right_gene"],
                    "gene_pair_id": gene_pair_id,
                    "fusion_name": f"{selected['left_gene']}--{selected['right_gene']}",
                },
                "atlas_collection": {
                    "is_collected": atlas_pair is not None,
                    "gene_pair_id": atlas_pair["gene_pair_id"] if atlas_pair else None,
                    "fusion_name": atlas_pair["fusion_name"] if atlas_pair else None,
                },
            },
            release,
            entity_level="daily_literature_explicit_fusion_event",
            evidence_limits=[
                "The event is an explicit gene-pair string extracted from the title or abstract of the newest relevant daily-index record.",
                "Daily-index relevance is an automated screening status, not human curation or a biological claim.",
                "Atlas collection indicates only whether the same directional gene pair is represented in the current core database release.",
            ],
        )

    def literature_breast_cancer_fusion_events() -> dict[str, Any]:
        """Return bounded, deduplicated explicit fusion events from breast-cancer literature.

        This is a reviewed disease-specific operation over the daily literature index.
        It intentionally searches article title/abstract text only and does not infer
        a cancer diagnosis from a gene pair or from graph proximity.
        """
        daily_database = application.state.daily_literature_database
        if not daily_database.is_file():
            raise HTTPException(status_code=503, detail="Daily literature database is unavailable")
        uri = f"file:{daily_database.resolve().as_posix()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=2.0)) as daily:
            daily.row_factory = sqlite3.Row
            daily.execute("PRAGMA query_only=ON")
            rows = daily.execute(
                "SELECT pmid,doi,title,journal,publication_date,abstract,relevance_status "
                "FROM daily_paper WHERE relevance_status LIKE '%RELEVANT' "
                "ORDER BY COALESCE(publication_date,'' ) DESC, COALESCE(pmid,'') DESC LIMIT 20000"
            ).fetchall()
        grouped: dict[str, dict[str, Any]] = {}
        for row in rows:
            title, abstract = str(row["title"] or ""), str(row["abstract"] or "")
            searchable = f"{title}\n{abstract}".lower()
            if not any(term in searchable for term in _BREAST_CANCER_TERMS):
                continue
            normalized = normalize_publication_date(row["publication_date"])
            # The disease/fusion context can appear in the title while the
            # explicit pair occurs only in the abstract.  Parse the article
            # as one bounded text unit so that a valid nearby title context is
            # not discarded merely because PubMed stores the fields separately.
            for left, right in explicit_fusion_events(f"{title}\n{abstract}"):
                gene_pair_id = f"{left}|{right}"
                record = grouped.setdefault(gene_pair_id, {
                    "gene_pair_id": gene_pair_id,
                    "fusion_name": f"{left}--{right}",
                    "article_count": 0,
                    "latest_publication_date": "0000-00-00",
                    "articles": [],
                })
                record["article_count"] += 1
                record["latest_publication_date"] = max(record["latest_publication_date"], normalized)
                if len(record["articles"]) < 5:
                    record["articles"].append({
                        "pmid": row["pmid"], "doi": row["doi"], "title": row["title"],
                        "journal": row["journal"], "publication_date": row["publication_date"],
                        "normalized_publication_date": normalized,
                    })
        events = sorted(
            grouped.values(),
            key=lambda item: (item["article_count"], item["latest_publication_date"], item["gene_pair_id"]),
            reverse=True,
        )[:100]
        pair_ids = [item["gene_pair_id"] for item in events]
        collected: dict[str, str] = {}
        if pair_ids:
            placeholders = ",".join("?" for _ in pair_ids)
            with repo.connect() as db:
                collected = {
                    row["gene_pair_id"]: row["fusion_name"]
                    for row in db.execute(
                        f"SELECT gene_pair_id,fusion_name FROM gene_pair WHERE gene_pair_id IN ({placeholders})",
                        pair_ids,
                    ).fetchall()
                }
                release = repo.release(db)
        else:
            with repo.connect() as db:
                release = repo.release(db)
        for item in events:
            pair_id = item["gene_pair_id"]
            item["atlas_collection"] = {
                "is_collected": pair_id in collected,
                "fusion_name": collected.get(pair_id),
            }
        return envelope(
            {"disease_scope": "breast_cancer", "matched_article_count": sum(item["article_count"] for item in events),
             "fusion_event_count": len(events), "fusion_events": events},
            release,
            entity_level="daily_literature_explicit_fusion_event",
            evidence_limits=[
                "Breast-cancer scope is determined by explicit English or Chinese disease terms in imported article titles or abstracts.",
                "Events are literal directional gene-pair strings with nearby fusion-, rearrangement-, translocation-, or chimeric-RNA language; standard assay, cell-line, subtype, and variant labels are excluded. Automated relevance screening is not human curation.",
                "Atlas collection only indicates representation in the current core release.",
            ],
        )

    @application.post("/api/v1/semantic-query")
    def semantic_query(body: SemanticQueryRequest, _: None = Depends(authorize)) -> dict[str, Any]:
        """Execute a small composable set of natural-language query primitives.

        This is deliberately not model-written SQL.  The planner may compose the
        reviewed operations, while this endpoint retains fixed data sources,
        bounded scans and explicit evidence semantics.
        """
        allowed_operations = {
            "atlas_counts", "latest_literature_fusion_event", "literature_gene_pairs",
            "literature_breast_cancer_fusion_events",
        }
        operations = list(dict.fromkeys(body.operations))
        if set(operations) - allowed_operations:
            raise HTTPException(status_code=422, detail="Unsupported semantic query operation")
        result: dict[str, Any] = {}
        release: dict[str, Any] = {}
        for operation in operations:
            if operation == "atlas_counts":
                counts, count_release, count_source = atlas_counts_from_public_snapshot()
                result[operation] = {"counts": counts, "source": count_source}
                release = count_release
            elif operation == "latest_literature_fusion_event":
                latest_result = latest_literature_fusion_event()
                result[operation] = latest_result["data"]
                release = latest_result["meta"]["data_release"]
            elif operation == "literature_gene_pairs":
                pairs, release = repo.literature_gene_pairs(limit=100)
                result[operation] = pairs
            elif operation == "literature_breast_cancer_fusion_events":
                breast_result = literature_breast_cancer_fusion_events()
                result[operation] = breast_result["data"]
                release = breast_result["meta"]["data_release"]
        return envelope(
            result,
            release,
            execution="bounded_composable_semantic_query",
            evidence_limits=[
                "Each operation uses a fixed read-only query; no model-written SQL or graph mutation is permitted.",
                "Counts use the deployed public Atlas export when available (with a core-database fallback), and daily literature relevance is an automated screening status.",
                "Disease-specific literature operations match explicit disease terms in imported titles or abstracts; they do not infer disease from graph relationships.",
            ],
        )

    @application.get("/api/v1/literature-claims/{gene_pair_id:path}")
    def literature_claims(
        gene_pair_id: str,
        evidence_types: str = Query(default="", max_length=300),
        polarity: str | None = Query(default=None, pattern="^(AFFIRMED|NEGATED)$"),
        limit: int = Query(default=25, ge=1, le=100),
        _: None = Depends(authorize),
    ) -> dict[str, Any]:
        aliases = {
            "BACKGROUND": "LITERATURE_MENTION", "METHODS": "LITERATURE_MENTION",
            "SAMPLE_DETECTION": "SAMPLE_DETECTION", "FUNCTIONAL": "FUNCTIONAL_ASSAY",
            "COMPUTATIONAL": "COMPUTATIONAL_PREDICTION", "CLINICAL": "CLINICAL_ASSOCIATION",
        }
        requested_types = [
            aliases.get(item.strip().upper(), item.strip().upper())
            for item in evidence_types.split(",") if item.strip()
        ]
        allowed_types = {
            "LITERATURE_MENTION", "SAMPLE_DETECTION", "COHORT_ASSOCIATION",
            "FUNCTIONAL_ASSAY", "MECHANISTIC_EVIDENCE", "COMPUTATIONAL_PREDICTION",
            "CLINICAL_ASSOCIATION", "THERAPEUTIC_RESPONSE",
        }
        if set(requested_types) - allowed_types:
            raise HTTPException(status_code=422, detail="Unsupported literature evidence type")
        result, release = repo.literature_claims(gene_pair_id, requested_types, polarity, limit)
        if result is None:
            raise HTTPException(status_code=404, detail="Gene pair not found")
        return envelope(
            result, release, entity_level="gene_pair",
            evidence_limits=[
                "Claim types derived from legacy mentions are conservative candidates and require source review.",
                "Background, method, sample detection, functional and clinical statements must remain separate.",
                "A classified claim is not proof of causality, pathogenicity, or clinical actionability.",
            ],
        )

    @application.get("/api/v1/research/gene-pairs/{gene_pair_id:path}/evidence-brief")
    def gene_pair_evidence_brief(
        gene_pair_id: str,
        claim_limit: int = Query(default=25, ge=1, le=100),
        _: None = Depends(authorize),
    ) -> dict[str, Any]:
        result, release = repo.gene_pair_evidence_brief(gene_pair_id, claim_limit)
        if result is None:
            raise HTTPException(status_code=404, detail="Gene pair not found")
        return envelope(
            result, release, workflow="atlas_plus_literature_claims",
            evidence_limits=[
                "Atlas observations and literature claims are reported separately before synthesis.",
                "Rule-derived claims require source review and cannot be promoted to functional or clinical evidence automatically.",
                "Absence in imported literature or tested normal data is not a biological negative.",
            ],
        )

    @application.get("/api/v1/literature-understanding/{gene_pair_id:path}")
    def literature_understanding(
        gene_pair_id: str,
        limit: int = Query(default=50, ge=1, le=100),
        _: None = Depends(authorize),
    ) -> dict[str, Any]:
        result, release = repo.literature_understanding(gene_pair_id, limit)
        if result is None:
            raise HTTPException(status_code=404, detail="Gene pair not found")
        return envelope(
            result, release, workflow="contextual_literature_understanding",
            evidence_limits=[
                "Sentence-only claims support retrieval and categorization, not mechanistic interpretation.",
                "Functional or mechanistic conclusions require paragraph context, study design, outcome and human acceptance.",
                "Consistency is assessed only across returned claim directions and is not a formal meta-analysis.",
            ],
        )

    @application.post("/api/v1/analytics/aggregate")
    def semantic_aggregate(
        body: SemanticAggregateRequest, _: None = Depends(authorize)
    ) -> dict[str, Any]:
        try:
            result, release = repo.semantic_aggregate(
                body.entity_level, body.group_by, body.metrics, body.filters, body.limit
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return envelope(
            result, release, execution="declarative_read_only_analytics",
            evidence_limits=[
                "Aggregates describe represented database observations, not population prevalence or causal enrichment.",
                "The response includes the normalized query plan so the statistical denominator remains auditable.",
            ],
        )

    @application.post("/api/v1/semantic-plan")
    def execute_semantic_plan(
        body: SemanticPlanRequest, _: None = Depends(authorize)
    ) -> dict[str, Any]:
        """Validate and execute a small, ordered semantic-plan DAG.

        This is the initial production path for general Atlas statistics.  It
        intentionally supports only reviewed Atlas aggregation steps; later
        releases can add Neo4j and RAG step adapters without weakening this
        validator or allowing free-form query languages.
        """
        started = time.monotonic()
        normalized_steps: list[dict[str, Any]] = []
        completed: set[str] = set()
        audit_base = {
            "request_id": str(uuid.uuid4()),
            "question_hash": body.question_hash or None,
            "run_source": body.run_source,
            "evaluation_run_id": body.evaluation_run_id if body.run_source == "evaluation" else None,
            "requested_data_release": body.data_release,
            "catalog_version": SEMANTIC_QUERY_CATALOG_VERSION,
        }
        try:
            if body.data_release != "current":
                raise CatalogError(
                    "UNSUPPORTED_DATA_RELEASE_SELECTOR",
                    "Only data_release='current' is accepted; it is resolved to a concrete release at execution.",
                    field="data_release", allowed_values=("current",),
                )
            seen_ids: set[str] = set()
            for raw_step in body.steps:
                step_id = str(raw_step.get("id") or "")
                if not step_id or len(step_id) > 80:
                    raise CatalogError("INVALID_STEP_ID", "Each plan step needs a unique id up to 80 characters.", step_id or None, "id")
                if step_id in seen_ids:
                    raise CatalogError("DUPLICATE_STEP_ID", "Plan step ids must be unique.", step_id, "id")
                seen_ids.add(step_id)
                dependencies = raw_step.get("depends_on", [])
                if not isinstance(dependencies, list) or any(not isinstance(item, str) for item in dependencies):
                    raise CatalogError("INVALID_DEPENDENCIES", "depends_on must be a list of earlier step ids.", step_id, "depends_on")
                missing = sorted(set(dependencies) - completed)
                if missing:
                    raise CatalogError(
                        "UNRESOLVED_DEPENDENCY", "A plan step depends on a missing or later step.",
                        step_id, "depends_on", tuple(missing),
                    )
                if raw_step.get("source") != "atlas" or raw_step.get("operation") != "aggregate":
                    raise CatalogError(
                        "UNSUPPORTED_PLAN_STEP", "This catalog version supports only source='atlas' and operation='aggregate'.",
                        step_id, "source", ("atlas/aggregate",),
                    )
                step = validate_aggregate_plan(raw_step)
                binding_steps = {binding["from_step"] for binding in step["input_bindings"]}
                if binding_steps - set(dependencies):
                    raise CatalogError("UNDECLARED_BINDING_DEPENDENCY", "Each input binding source must also be listed in depends_on.", step_id, "input_bindings", tuple(dependencies))
                step["depends_on"] = dependencies
                normalized_steps.append(step)
                completed.add(step_id)

            step_results: list[dict[str, Any]] = []
            rows_by_step: dict[str, list[dict[str, Any]]] = {}
            release: dict[str, Any] = {}
            for step in normalized_steps:
                execution_step = {**step, "filters": dict(step["filters"])}
                resolved_bindings: list[dict[str, Any]] = []
                for binding in step["input_bindings"]:
                    values = {row.get(binding["from_field"]) for row in rows_by_step.get(binding["from_step"], []) if isinstance(row, dict) and row.get(binding["from_field"]) is not None}
                    if not values:
                        raise CatalogError("EMPTY_DEPENDENCY_RESULT", "The earlier step returned no usable value for this input binding.", step["id"], "input_bindings", (binding["from_field"],))
                    if len(values) != 1:
                        raise CatalogError("AMBIGUOUS_DEPENDENCY_RESULT", "The earlier step returned multiple values; narrow it before binding a later filter.", step["id"], "input_bindings", (binding["from_field"],))
                    value = next(iter(values))
                    execution_step["filters"][binding["filter"]] = value
                    resolved_bindings.append({**binding, "value": value})
                aggregate, release = repo.semantic_aggregate(
                    execution_step["entity_level"], execution_step["group_by"], execution_step["metrics"], execution_step["filters"], execution_step["limit"], execution_step["per_group_limit"],
                )
                rows_by_step[step["id"]] = aggregate["rows"]
                step_results.append({
                    "id": step["id"],
                    "source": step["source"],
                    "operation": step["operation"],
                    "query_plan": aggregate["query_plan"],
                    "resolved_input_bindings": resolved_bindings,
                    "metric_definitions": step["metric_definitions"],
                    "metric_semantics": step["metric_semantics"],
                    "rows": aggregate["rows"],
                    "result_summary": {"row_count": len(aggregate["rows"]), "truncated": len(aggregate["rows"]) >= step["limit"]},
                })
            elapsed_ms = round((time.monotonic() - started) * 1000, 2)
            resolved_release = release.get("run_id") or release.get("source_fingerprint") or "unknown"
            write_audit_event({
                **audit_base,
                "status": "completed",
                "resolved_data_release": resolved_release,
                "normalized_plan": normalized_steps,
                "result_summary": [item["result_summary"] for item in step_results],
                "duration_ms": elapsed_ms,
                "replanned": body.replanned,
            })
            return envelope(
                {"steps": step_results}, release,
                execution="validated_semantic_plan",
                semantic_catalog_version=SEMANTIC_QUERY_CATALOG_VERSION,
                requested_data_release="current",
                resolved_data_release=resolved_release,
                audit={"enabled": True, "question_content_logged": False, "replanned": body.replanned},
                evidence_limits=[
                    "Each metric follows the catalog definition returned with the result.",
                    "Cross-sample reproducibility is a count-based repeat-observation signal, not biological reproducibility or population prevalence.",
                    "Rows describe represented observations in the resolved data release.",
                ],
            )
        except CatalogError as exc:
            write_audit_event({
                **audit_base,
                "status": "validation_failed",
                "validation_error": exc.as_dict(),
                "normalized_plan": normalized_steps,
                "duration_ms": round((time.monotonic() - started) * 1000, 2),
                "replanned": body.replanned,
            })
            raise

    @application.post("/api/v1/rag/search")
    def rag_search(body: RAGSearchRequest, _: None = Depends(authorize)) -> dict[str, Any]:
        retriever = application.state.rag_retriever
        if retriever is None:
            raise HTTPException(status_code=503, detail="Neo4j RAG is not configured")
        try:
            result = retriever.search(body.query, body.gene_pair_id, body.top_k)
        except RAGConfigurationError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:
            LOGGER.warning("rag_search_failed error=%s", type(exc).__name__)
            raise HTTPException(status_code=503, detail="Neo4j RAG retrieval is unavailable") from exc
        with repo.connect() as db:
            release = repo.release(db)
        return envelope(
            result, release, workflow="neo4j_hybrid_graph_rag",
            evidence_limits=[
                "Retrieved passages are ranked evidence candidates, not verified conclusions.",
                "Vector similarity and graph proximity do not establish causality or clinical actionability.",
                "Answers must preserve DOI/PMID, passage text, claim review status and release provenance.",
            ],
        )

    @application.get("/api/v1/rag/status")
    def rag_status(_: None = Depends(authorize)) -> dict[str, Any]:
        retriever = application.state.rag_retriever
        if retriever is None:
            return {"configured": False, "ready": False}
        try:
            return {"configured": True, **retriever.status()}
        except Exception as exc:
            LOGGER.warning("rag_status_failed error=%s", type(exc).__name__)
            return {"configured": True, "ready": False, "error": type(exc).__name__}

    @application.post("/api/v1/internal/analyze")
    def sandboxed_analysis(
        body: SandboxedAnalysisRequest, _: None = Depends(authorize)
    ) -> dict[str, Any]:
        if os.getenv("ANALYSIS_SANDBOX_ENABLED", "false").lower() not in {"1", "true", "yes", "on"}:
            raise HTTPException(status_code=404, detail="Analysis sandbox is disabled")
        if len(json.dumps(body.data, ensure_ascii=False)) > 1_000_000:
            raise HTTPException(status_code=422, detail="Analysis input exceeds the size limit")
        try:
            outcome = AnalysisSandbox(
                timeout_seconds=float(os.getenv("ANALYSIS_SANDBOX_TIMEOUT", "5")),
                max_output_bytes=int(os.getenv("ANALYSIS_SANDBOX_MAX_OUTPUT_BYTES", "1000000")),
            ).run(body.program, body.data)
        except (SandboxViolation, TimeoutError, subprocess.TimeoutExpired) as exc:
            raise HTTPException(status_code=422, detail="Sandboxed analysis was rejected") from exc
        return envelope(
            {"result": outcome.result, "duration_ms": outcome.duration_ms, "output_bytes": outcome.output_bytes},
            {}, execution="isolated_json_analysis",
            evidence_limits=["The analysis can only transform supplied JSON and has no database, file, process, or network capability."],
        )

    @application.get("/api/v1/cell-lines/{cell_line}/isoforms/ranking")
    def rank_cell_line_isoforms(
        cell_line: str,
        metric: str = Query(default="pooled_ffpm"),
        limit: int = Query(default=10, ge=1, le=100),
        _: None = Depends(authorize),
    ) -> dict[str, Any]:
        try:
            rows, release = repo.rank_cell_line_isoforms(cell_line, metric, limit)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return envelope(
            rows, release,
            ranking={"entity_level": "isoform", "metric": metric, "cell_line": cell_line, "cohort": "Cancer"},
            evidence_limits=[
                "RECONSTRUCTED_FFPM is fusion support reads per million mapped reads, not TPM, FPKM, absolute expression, or cross-pipeline normalization.",
                "Pooled FFPM divides summed eligible support reads by summed mapped reads across represented samples of the exact cell-line name.",
            ],
        )

    @application.get("/api/v1/landscape/splicing")
    def splice_landscape(cancer: str = Query(default="", max_length=120), _: None = Depends(authorize)) -> dict[str, Any]:
        rows, release = repo.splice_landscape(cancer)
        return envelope(rows, release, cancer_filter=cancer, evidence_limits=["Splice-type labels follow the atlas pipeline classification and are not experimental validation."])

    @application.get("/api/v1/evidence/quality")
    def evidence_quality(_: None = Depends(authorize)) -> dict[str, Any]:
        result, release = repo.evidence_quality()
        return envelope(result, release, evidence_limits=["Completeness metrics describe available fields and annotations, not biological truth or clinical validity."])

    @application.get("/api/v1/evidence/{entity_level}/{entity_id:path}")
    def evidence_summary(
        entity_level: str, entity_id: str, _: None = Depends(authorize)
    ) -> dict[str, Any]:
        try:
            result, release = repo.evidence_summary(entity_level, entity_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if result is None:
            raise HTTPException(status_code=404, detail="Evidence entity not found")
        return envelope(
            result,
            release,
            entity_level=entity_level,
            evidence_limits=[
                "The tier summarizes observational breadth and component completeness only.",
                "It is not a pathogenicity, oncogenicity, functional, validation, or clinical grade.",
                "Absence from tested normal data does not prove cancer specificity.",
            ],
        )

    @application.get("/api/v1/breakpoints/{breakpoint_id:path}")
    def breakpoint(breakpoint_id: str, _: None = Depends(authorize)) -> dict[str, Any]:
        result, release = repo.breakpoint(breakpoint_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Breakpoint not found")
        return envelope(result, release, entity_level="breakpoint")

    @application.get("/api/v1/isoforms/{isoform_id:path}")
    def isoform(
        isoform_id: str,
        include_sequence: bool = Query(default=False),
        _: None = Depends(authorize),
    ) -> dict[str, Any]:
        result, release = repo.isoform(isoform_id, include_sequence)
        if result is None:
            raise HTTPException(status_code=404, detail="Isoform not found")
        return envelope(result, release, entity_level="isoform", evidence_limits=[METHODOLOGY["sequence"]])

    @application.post("/api/v1/isoforms/compare")
    def compare(body: CompareRequest, _: None = Depends(authorize)) -> dict[str, Any]:
        try:
            rows, release = repo.compare_isoforms(body.isoform_ids)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return envelope(rows, release, requested=len(body.isoform_ids), returned=len(rows))

    @application.get("/api/v1/normal-evidence/{isoform_id:path}")
    def normal_evidence(isoform_id: str, _: None = Depends(authorize)) -> dict[str, Any]:
        result, release = repo.normal_evidence(isoform_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Isoform not found")
        return envelope(result, release, entity_level="isoform", evidence_limits=[METHODOLOGY["normal"]])

    @application.get("/api/v1/statistics")
    def statistics(_: None = Depends(authorize)) -> dict[str, Any]:
        result = repo.metadata()
        return envelope(result, result["release"], statistic_scope="current_release")

    @application.post("/api/v1/internal/nl2sql")
    def internal_nl2sql(body: NL2SQLRequest, _: None = Depends(authorize)) -> dict[str, Any]:
        if os.getenv("NL2SQL_ENABLED", "false").lower() not in {"1", "true", "yes", "on"}:
            raise HTTPException(status_code=404, detail="NL2SQL is disabled")
        validator = SQLValidator()
        query = validator.validate(body.sql, body.parameters)
        executor = ReadOnlySQLExecutor(
            repo.database,
            timeout_seconds=float(os.getenv("NL2SQL_TIMEOUT", "30")),
            max_rows=int(os.getenv("NL2SQL_MAX_ROWS", "100")),
            max_plan_steps=int(os.getenv("NL2SQL_MAX_PLAN_STEPS", "80")),
        )
        result = executor.execute(query)
        return envelope(
            {
                "columns": result.columns, "rows": result.rows,
                "row_count": result.row_count, "truncated": result.truncated,
                "duration_ms": result.duration_ms, "query_id": result.query_id,
            },
            {},
            execution="validated_read_only_sql",
        )

    @application.get("/api/v1/methodology/{topic}")
    def methodology(topic: str, _: None = Depends(authorize)) -> dict[str, Any]:
        if topic not in METHODOLOGY:
            raise HTTPException(status_code=404, detail="Methodology topic not found")
        with repo.connect() as db:
            release = repo.release(db)
        return envelope({"topic": topic, "text": METHODOLOGY[topic]}, release)

    return application


app = create_app()

