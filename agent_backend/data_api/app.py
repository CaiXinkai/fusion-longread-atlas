"""Independent, versioned, read-only data API for the Fusion Atlas Agent."""
from __future__ import annotations

import os
import json
import logging
import secrets
import sqlite3
import subprocess
import time
import uuid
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


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATABASE = ROOT / "analysis" / "database" / "fusion_longread_core.sqlite"
NORMAL_STATES = {
    "DETECTED_EXACT_ISOFORM", "RELATED_EVIDENCE_ONLY",
    "NOT_DETECTED_IN_TESTED_NORMAL_DATA", "UNTESTED",
}
LOGGER = logging.getLogger("fusion_data_api")
LOGGER.setLevel(logging.INFO)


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


def create_app(
    repository: ReadOnlyRepository | None = None,
    internal_token: str | None = None,
    rag_retriever: Neo4jRAGRetriever | None = None,
) -> FastAPI:
    repo = repository or ReadOnlyRepository(
        os.getenv("FUSION_DATABASE", str(DEFAULT_DATABASE)),
        float(os.getenv("DATA_API_QUERY_TIMEOUT", "10")),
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
    application.state.readiness_cache = None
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

    @application.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "service": "fusion-data-api", "api_version": "1.0.0",
                "rag_configured": application.state.rag_retriever is not None}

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
    def metadata(_: None = Depends(authorize)) -> dict[str, Any]:
        result = repo.metadata()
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
        _: None = Depends(authorize),
    ) -> dict[str, Any]:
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
