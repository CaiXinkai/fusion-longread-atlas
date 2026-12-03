"""FastAPI service for the Pan-Cancer Fusion RNA Isoform Atlas agent."""
from __future__ import annotations

import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from fusion_tools import FusionTools, extract_fusion_term
from hermes_runtime import HermesFusionAgent, public_trace
from local_service_url import validate_loopback_http_url
from skill_agent import SkillAgent
from blast_service import blast_status, router as blast_router
from genome_reference import router as genome_reference_router


ROOT = Path(__file__).resolve().parents[1]
DATABASE = Path(os.getenv("FUSION_DATABASE", ROOT / "analysis/database/fusion_longread_core.sqlite"))
SKILLS_ROOT = Path(__file__).resolve().parent / "skills"


_PUBLICATION_MONTHS = {
    name: index
    for index, name in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"),
        start=1,
    )
}


def normalized_publication_date(value: str | None) -> str:
    """Return an ISO sort/display date for PubMed's variable publication dates.

    PubMed records may contain a year, a year and month, or a complete date.
    Missing components use the first possible day so every record has one
    deterministic publication-date position without using its import time.
    """
    text = str(value or "").strip()
    match = re.fullmatch(
        r"(?P<year>\d{4})(?:[-\s](?P<month>\d{1,2}|[A-Za-z]{3,9})(?:[-\s](?P<day>\d{1,2}))?)?",
        text,
    )
    if not match:
        return "0000-00-00"
    year = int(match["year"])
    raw_month = match["month"]
    if not raw_month:
        return f"{year:04d}-01-01"
    month = int(raw_month) if raw_month.isdigit() else _PUBLICATION_MONTHS.get(raw_month[:3].lower())
    if not month or not 1 <= month <= 12:
        return "0000-00-00"
    day = int(match["day"] or 1)
    if not 1 <= day <= 31:
        return "0000-00-00"
    # Lexicographic ISO ordering only needs a valid, padded date.  Clamp an
    # occasional malformed day rather than silently falling back to import time.
    if month == 2:
        day = min(day, 29)
    elif month in {4, 6, 9, 11}:
        day = min(day, 30)
    return f"{year:04d}-{month:02d}-{day:02d}"


def public_daily_relevance_reason(value: str | None) -> str:
    """Avoid exposing provider failures through the public literature feed."""
    reason = (value or "").strip()
    if re.search(r"(?:httperror|http error|payment required|screen_error|api key)", reason, re.IGNORECASE):
        return ""
    return reason


class LazyFusionTools:
    """Keep legacy modes available without opening SQLite in Skill mode."""

    def __init__(self, database: Path):
        self.database = database
        self.instance: FusionTools | None = None

    def __getattr__(self, name: str):
        if self.instance is None:
            self.instance = FusionTools(self.database)
        return getattr(self.instance, name)


tools = LazyFusionTools(DATABASE)
_skill_agent: SkillAgent | None = None
_hermes_agents: dict[str, HermesFusionAgent] = {}

app = FastAPI(title="Fusion Atlas Agent API", version="0.1.0")
origins = [x.strip() for x in os.getenv(
    "ALLOWED_ORIGINS", "http://127.0.0.1:8000,http://localhost:8000"
).split(",") if x.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)
app.include_router(blast_router)
app.include_router(genome_reference_router)


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=6000)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    language: Literal["zh", "en"] = "zh"
    history: list[Message] = Field(default_factory=list, max_length=12)
    model_provider: Literal["ollama", "deepseek"] | None = None
    # Evaluation traffic must identify itself so privacy-preserving runtime
    # analytics never treat benchmark prompts as production demand.
    run_source: Literal["production", "evaluation"] = "production"
    evaluation_run_id: str | None = Field(default=None, max_length=128)


class Citation(BaseModel):
    label: str
    url: str


class ChatResponse(BaseModel):
    answer: str
    citations: list[Citation] = Field(default_factory=list)
    mode: Literal["hermes_agent", "skill_agent", "agent", "deepseek", "local_llm", "local"]
    tools_used: list[str] = Field(default_factory=list)
    request_id: str | None = None
    skill: str | None = None
    route_source: str | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)


TOOL_SCHEMAS = [
    {"type": "function", "name": "overview", "description": "Return database-level counts and release metadata.", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"type": "function", "name": "search_fusions", "description": "Search gene pairs and summarize cancer and normal evidence.", "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "cancer": {"type": "string"}, "min_cell_lines": {"type": "integer", "minimum": 0}, "normal_detected": {"type": ["boolean", "null"]}, "limit": {"type": "integer", "minimum": 1, "maximum": 25}}, "required": ["query", "cancer", "min_cell_lines", "normal_detected", "limit"], "additionalProperties": False}},
    {"type": "function", "name": "get_gene_pair", "description": "Get breakpoints and observations for an exact gene-pair ID or fusion name.", "parameters": {"type": "object", "properties": {"gene_pair_id": {"type": "string"}}, "required": ["gene_pair_id"], "additionalProperties": False}},
    {"type": "function", "name": "get_isoform", "description": "Get one exact isoform and its observations.", "parameters": {"type": "object", "properties": {"isoform_id": {"type": "string"}}, "required": ["isoform_id"], "additionalProperties": False}},
    {"type": "function", "name": "compare_isoforms", "description": "Compare up to ten exact isoform IDs.", "parameters": {"type": "object", "properties": {"isoform_ids": {"type": "array", "items": {"type": "string"}, "maxItems": 10}}, "required": ["isoform_ids"], "additionalProperties": False}},
    {"type": "function", "name": "methodology", "description": "Explain database scope and caveats.", "parameters": {"type": "object", "properties": {"topic": {"type": "string", "enum": ["overview", "normal", "sequence", "confidence", "ffpm"]}}, "required": ["topic"], "additionalProperties": False}},
]


SYSTEM_INSTRUCTIONS = """You are the read-only assistant for the Pan-Cancer Fusion RNA Isoform Atlas.
Use tools for every factual database claim. Never invent counts, identifiers, clinical meaning or citations.
High-confidence detection is not pathogenicity. Absence from normal references is not proof of cancer specificity.
Reference-guided sequence reconstruction is not experimental full-length validation.
Answer in the user's requested language. Be concise, state the entity level, and distinguish database evidence from interpretation.
Do not provide clinical diagnosis or treatment recommendations."""


def ollama_tools() -> list[dict[str, Any]]:
    """Convert Responses API tool schemas to Ollama chat tool schemas."""
    return [{
        "type": "function",
        "function": {
            "name": tool["name"],
            "description": tool["description"],
            "parameters": tool["parameters"],
        },
    } for tool in TOOL_SCHEMAS]


def ollama_chat(messages: list[dict[str, Any]]) -> dict[str, Any]:
    base_url = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
    payload = json.dumps({
        "model": os.getenv("OLLAMA_MODEL", "qwen3:4b-instruct"),
        "messages": messages,
        "tools": ollama_tools(),
        "stream": False,
        "think": False,
        "options": {"temperature": 0.1, "num_ctx": 8192},
    }, ensure_ascii=False).encode("utf-8")
    request = Request(
        f"{base_url}/api/chat",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=float(os.getenv("OLLAMA_TIMEOUT", "180"))) as response:
            return json.load(response)
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"Ollama returned HTTP {exc.code}: {detail}") from exc
    except URLError as exc:
        raise RuntimeError("Cannot connect to the local Ollama service") from exc


def execute_tool(name: str, arguments: dict[str, Any]) -> Any:
    functions = {
        "overview": tools.overview,
        "search_fusions": tools.search_fusions,
        "get_gene_pair": tools.get_gene_pair,
        "get_isoform": tools.get_isoform,
        "compare_isoforms": tools.compare_isoforms,
        "methodology": tools.methodology,
    }
    if name not in functions:
        raise ValueError(f"Unknown tool: {name}")
    return functions[name](**arguments)


def citations_for_payload(payload: Any) -> list[dict[str, str]]:
    ids: list[tuple[str, str]] = []
    records = payload if isinstance(payload, list) else [payload]
    for record in records:
        if not isinstance(record, dict):
            continue
        pair = record.get("gene_pair", record)
        pair_id = pair.get("gene_pair_id") if isinstance(pair, dict) else None
        label = pair.get("fusion_name", pair_id) if isinstance(pair, dict) else pair_id
        if pair_id:
            ids.append((str(label), f"fusion.html?id={quote(str(pair_id), safe='')}"))
    seen = set()
    return [{"label": label, "url": url} for label, url in ids if not (url in seen or seen.add(url))][:8]


def local_answer(request: ChatRequest) -> ChatResponse:
    q = request.message.strip()
    lower = q.lower()
    zh = request.language == "zh"
    if any(x in lower for x in ("多少", "概况", "overview", "how many", "总数")):
        data = tools.overview()
        answer = (
            f"当前数据库包含 {data['gene_pair']:,} 个 gene pair、{data['breakpoint']:,} 个 breakpoint 和 {data['isoform']:,} 个 isoform；"
            f"覆盖 {data['cancer_cell_lines']} 个癌症细胞系和 {data['cancer_types']} 个癌种。{data['normal_detected_isoforms']} 个 isoform 在正常长读长数据中严格匹配。"
            if zh else
            f"The database contains {data['gene_pair']:,} gene pairs, {data['breakpoint']:,} breakpoints and {data['isoform']:,} isoforms across {data['cancer_cell_lines']} cancer cell lines and {data['cancer_types']} cancer types. {data['normal_detected_isoforms']} isoforms have strict long-read normal matches."
        )
        return ChatResponse(answer=answer, mode="local", tools_used=["overview"])
    term = extract_fusion_term(q)
    if term:
        rows = tools.search_fusions(query=term, limit=10)
        if not rows:
            # Search either partner because public fusion names may use different delimiters.
            rows = tools.search_fusions(query=term.split("--")[0], limit=10)
            rows = [r for r in rows if term.split("--")[1].upper() in r["fusion_name"].upper()]
        if rows:
            r = rows[0]
            answer = (
                f"找到 {r['fusion_name']}：{r['breakpoint_count']} 个 breakpoint、{r['isoform_count']} 个 isoform，"
                f"在 {r['cancer_cell_line_count']} 个癌症细胞系中有观测；{r['normal_isoform_count']} 个 isoform 存在严格正常长读长匹配。"
                if zh else
                f"Found {r['fusion_name']}: {r['breakpoint_count']} breakpoints and {r['isoform_count']} isoforms, observed in {r['cancer_cell_line_count']} cancer cell lines; {r['normal_isoform_count']} isoforms have strict long-read normal matches."
            )
            return ChatResponse(answer=answer, citations=[Citation(**x) for x in citations_for_payload(rows[:1])], mode="local", tools_used=["search_fusions"])
    method = "normal" if any(x in lower for x in ("normal", "gtex", "正常")) else "overview"
    note = tools.methodology(method)["text"]
    if zh:
        note = {
            "normal": "GTEx 复发融合是外部 breakpoint 层级注释；独立聚类的正常长读长样本提供 isoform 层级匹配。任一来源中未检出都不能证明癌症特异性。",
            "overview": "本图谱区分保留方向的 gene pair、聚类后的 breakpoint 以及由剪接链定义的 isoform，并将生物学实体与样本观测分开存储。",
        }[method]
    intro = "当前未配置大模型，我使用本地受控查询回答。" if zh else "No language model is configured, so this answer uses the local controlled-query mode."
    return ChatResponse(answer=f"{intro}\n\n{note}", mode="local", tools_used=["methodology"])


def agent_answer(request: ChatRequest) -> ChatResponse:
    from openai import OpenAI

    client = OpenAI()
    model = os.getenv("OPENAI_MODEL", "gpt-5.4-mini")
    instructions = SYSTEM_INSTRUCTIONS
    input_items: list[Any] = [
        {"role": m.role, "content": m.content} for m in request.history[-8:]
    ] + [{"role": "user", "content": request.message}]
    used: list[str] = []
    citations: list[dict[str, str]] = []
    for _ in range(5):
        response = client.responses.create(
            model=model,
            instructions=instructions + f"\nRequested language: {request.language}",
            tools=TOOL_SCHEMAS,
            input=input_items,
            store=False,
        )
        input_items.extend(response.output)
        calls = [item for item in response.output if item.type == "function_call"]
        if not calls:
            return ChatResponse(
                answer=response.output_text or ("暂无可用回答。" if request.language == "zh" else "No answer is available."),
                citations=[Citation(**x) for x in citations], mode="agent", tools_used=used,
            )
        for call in calls:
            arguments = json.loads(call.arguments)
            result = execute_tool(call.name, arguments)
            used.append(call.name)
            citations.extend(citations_for_payload(result))
            input_items.append({
                "type": "function_call_output",
                "call_id": call.call_id,
                "output": json.dumps(result, ensure_ascii=False, default=str),
            })
    raise RuntimeError("Agent exceeded the tool-call limit")


def deepseek_answer(request: ChatRequest) -> ChatResponse:
    """Use DeepSeek's OpenAI-compatible Chat Completions tool interface."""
    from openai import OpenAI

    client = OpenAI(
        api_key=os.environ["DEEPSEEK_API_KEY"],
        base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
    )
    messages: list[Any] = [{
        "role": "system",
        "content": SYSTEM_INSTRUCTIONS + f"\nRequested language: {request.language}",
    }]
    messages.extend({"role": m.role, "content": m.content} for m in request.history[-8:])
    messages.append({"role": "user", "content": request.message})
    used: list[str] = []
    citations: list[dict[str, str]] = []
    for _ in range(5):
        completion = client.chat.completions.create(
            model=os.getenv("DEEPSEEK_MODEL", "deepseek-flash"),
            messages=messages,
            tools=ollama_tools(),
            stream=False,
            extra_body={"thinking": {"type": "disabled"}},
        )
        message = completion.choices[0].message
        calls = message.tool_calls or []
        if not calls:
            answer = (message.content or "").strip()
            if not answer:
                answer = "暂无可用回答。" if request.language == "zh" else "No answer is available."
            return ChatResponse(
                answer=answer,
                citations=[Citation(**x) for x in citations],
                mode="deepseek",
                tools_used=used,
            )
        messages.append(message)
        for call in calls:
            name = call.function.name
            arguments = json.loads(call.function.arguments)
            result = execute_tool(name, arguments)
            used.append(name)
            citations.extend(citations_for_payload(result))
            messages.append({
                "role": "tool",
                "tool_call_id": call.id,
                "content": json.dumps(result, ensure_ascii=False, default=str),
            })
    raise RuntimeError("DeepSeek exceeded the tool-call limit")


def local_llm_answer(request: ChatRequest) -> ChatResponse:
    messages: list[dict[str, Any]] = [{
        "role": "system",
        "content": SYSTEM_INSTRUCTIONS + f"\nRequested language: {request.language}",
    }]
    messages.extend({"role": m.role, "content": m.content} for m in request.history[-8:])
    messages.append({"role": "user", "content": request.message})
    used: list[str] = []
    citations: list[dict[str, str]] = []
    for _ in range(5):
        response = ollama_chat(messages)
        message = response.get("message") or {}
        calls = message.get("tool_calls") or []
        if not calls:
            answer = str(message.get("content") or "").strip()
            if not answer:
                answer = "暂无可用回答。" if request.language == "zh" else "No answer is available."
            return ChatResponse(
                answer=answer,
                citations=[Citation(**x) for x in citations],
                mode="local_llm",
                tools_used=used,
            )
        messages.append(message)
        for call in calls:
            function = call.get("function") or {}
            name = str(function.get("name") or "")
            arguments = function.get("arguments") or {}
            if isinstance(arguments, str):
                arguments = json.loads(arguments)
            result = execute_tool(name, arguments)
            used.append(name)
            citations.extend(citations_for_payload(result))
            messages.append({
                "role": "tool",
                "tool_name": name,
                "content": json.dumps(result, ensure_ascii=False, default=str),
            })
    raise RuntimeError("Local model exceeded the tool-call limit")


def skill_agent_instance() -> SkillAgent:
    global _skill_agent
    if _skill_agent is None:
        _skill_agent = SkillAgent.from_default_configuration(SKILLS_ROOT)
    return _skill_agent


def available_model_providers() -> dict[str, Any]:
    available = ["ollama"]
    if os.getenv("DEEPSEEK_API_KEY", "").strip():
        available.append("deepseek")
    default = os.getenv("HERMES_MODEL_PROVIDER", "ollama").strip().lower()
    if default not in available:
        default = "ollama"
    return {"available": available, "default": default}


def hermes_agent_instance(provider: str = "ollama") -> HermesFusionAgent:
    providers = available_model_providers()
    if provider not in providers["available"]:
        raise ValueError("Requested model provider is not configured")
    if provider not in _hermes_agents:
        _hermes_agents[provider] = HermesFusionAgent.from_provider(SKILLS_ROOT, provider)
    return _hermes_agents[provider]


def hermes_agent_answer(request: ChatRequest) -> ChatResponse:
    providers = available_model_providers()
    provider = request.model_provider or providers["default"]
    turn = hermes_agent_instance(provider).handle(
        message=request.message, language=request.language,
        history=[{"role": item.role, "content": item.content} for item in request.history[-8:]],
        run_source=request.run_source, evaluation_run_id=request.evaluation_run_id,
    )
    return ChatResponse(
        answer=turn.answer, citations=[Citation(**item) for item in turn.citations],
        mode="hermes_agent", tools_used=turn.tools_used, request_id=turn.request_id,
        skill="hermes-runtime", route_source="iterative-research-agent",
        evidence={**public_trace(turn), "model_provider": provider},
    )


def skill_agent_answer(request: ChatRequest) -> ChatResponse:
    turn = skill_agent_instance().handle(
        message=request.message,
        language=request.language,
        history=[{"role": item.role, "content": item.content} for item in request.history[-8:]],
    )
    return ChatResponse(
        answer=turn.answer,
        citations=[Citation(**item) for item in turn.citations],
        mode="skill_agent",
        tools_used=turn.tools_used,
        request_id=turn.request_id,
        skill=turn.skill,
        route_source=turn.route_source,
        evidence=turn.evidence,
    )


def configured_mode() -> Literal["hermes_agent", "skill_agent", "agent", "deepseek", "local_llm", "local"]:
    if os.getenv("HERMES_AGENT_ENABLED", "").lower() in {"1", "true", "yes"}:
        return "hermes_agent"
    if os.getenv("SKILL_AGENT_ENABLED", "").lower() in {"1", "true", "yes"}:
        return "skill_agent"
    if os.getenv("OPENAI_API_KEY"):
        return "agent"
    if os.getenv("DEEPSEEK_API_KEY"):
        return "deepseek"
    if os.getenv("OLLAMA_ENABLED", "").lower() in {"1", "true", "yes"}:
        return "local_llm"
    return "local"


def skill_agent_readiness() -> dict[str, Any]:
    """Check private dependencies without returning tokens, paths or model lists."""
    data_api = validate_loopback_http_url(
        os.getenv("FUSION_DATA_API_URL", "http://127.0.0.1:18100"), "Data API"
    )
    headers = {}
    if os.getenv("DATA_API_TOKEN"):
        headers["X-Internal-Token"] = os.environ["DATA_API_TOKEN"]
    request = Request(f"{data_api}/api/ready", headers=headers, method="GET")
    with urlopen(
        request,
        timeout=float(os.getenv("DATA_API_READY_TIMEOUT", "30")),
    ) as response:
        data_status = json.load(response)
    if not data_status.get("ready"):
        raise RuntimeError("Data API is not ready")
    model_status = skill_agent_instance().model.client.status()
    if not model_status.get("reachable") or not model_status.get("model_available"):
        raise RuntimeError("Configured local model is not ready")
    return {
        "status": "ready",
        "mode": "skill_agent",
        "data_api": "ready",
        "model": "ready",
        "skills": len(skill_agent_instance().registry.names()),
        "nl2sql": "enabled" if skill_agent_instance().nl2sql is not None else "disabled",
    }


def hermes_readiness() -> dict[str, Any]:
    """Validate shared data access and configured provider without exposing secrets."""
    data_api = validate_loopback_http_url(
        os.getenv("FUSION_DATA_API_URL", "http://127.0.0.1:18100"), "Data API"
    )
    headers = {"X-Internal-Token": os.environ["DATA_API_TOKEN"]} if os.getenv("DATA_API_TOKEN") else {}
    with urlopen(Request(f"{data_api}/api/ready", headers=headers, method="GET"),
                 timeout=float(os.getenv("DATA_API_READY_TIMEOUT", "30"))) as response:
        data_status = json.load(response)
    if not data_status.get("ready"):
        raise RuntimeError("Data API is not ready")
    providers = available_model_providers()
    default = providers["default"]
    if default == "ollama":
        model_status = hermes_agent_instance("ollama").planner.client.status()
        if not model_status.get("reachable") or not model_status.get("model_available"):
            raise RuntimeError("Configured local model is not ready")
    else:
        hermes_agent_instance(default)
    return {
        "status": "ready", "mode": "hermes_agent", "data_api": "ready",
        "model_provider": default, "available_model_providers": providers["available"],
        "skills": len(hermes_agent_instance(default).registry.names()),
        "runtime": "plan-execute-observe-replan",
    }


@app.get("/api/health")
def health() -> dict[str, Any]:
    mode = configured_mode()
    if mode == "hermes_agent":
        provider = available_model_providers()["default"]
        agent = hermes_agent_instance(provider)
        return {"status": "ok", "mode": mode, "skills": len(agent.registry.names()),
                "runtime": "plan-execute-observe-replan", "data_api": "configured",
                "model_provider": provider, "blast": blast_status()}
    if mode == "skill_agent":
        agent = skill_agent_instance()
        return {
            "status": "ok",
            "mode": mode,
            "skills": len(agent.registry.names()),
            "data_api": "configured",
            "nl2sql": "enabled" if agent.nl2sql is not None else "disabled",
            "blast": blast_status(),
        }
    return {"status": "ok", "mode": mode, "database": tools.overview(), "blast": blast_status()}


@app.get("/api/ready")
def ready() -> dict[str, Any]:
    if configured_mode() == "hermes_agent":
        try:
            return hermes_readiness()
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"Agent dependencies unavailable: {type(exc).__name__}") from exc
    if configured_mode() != "skill_agent":
        return {"status": "ready", "mode": configured_mode()}
    try:
        return skill_agent_readiness()
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Agent dependencies unavailable: {type(exc).__name__}") from exc


@app.post("/api/chat", response_model=ChatResponse)
def chat(request: ChatRequest) -> ChatResponse:
    try:
        mode = configured_mode()
        if mode == "hermes_agent":
            return hermes_agent_answer(request)
        if mode == "skill_agent":
            return skill_agent_answer(request)
        if mode == "agent":
            return agent_answer(request)
        if mode == "deepseek":
            return deepseek_answer(request)
        if mode == "local_llm":
            return local_llm_answer(request)
        return local_answer(request)
    except Exception as exc:
        # Do not leak API keys, paths or database internals through production errors.
        raise HTTPException(status_code=500, detail=f"Agent request failed: {type(exc).__name__}") from exc


@app.get("/api/model-providers")
def model_providers() -> dict[str, Any]:
    """Expose provider availability without returning models, URLs or credentials."""
    return available_model_providers()


def fetch_literature_corpus_metrics() -> dict[str, Any] | None:
    """Proxy the canonical Data API metric contract for the public homepage."""
    base_url = validate_loopback_http_url(
        os.getenv("FUSION_DATA_API_URL", "http://127.0.0.1:18100"), "Data API",
    )
    headers = {"X-Internal-Token": os.environ["DATA_API_TOKEN"]} if os.getenv("DATA_API_TOKEN") else {}
    try:
        with urlopen(Request(f"{base_url}/api/v1/literature/corpus-metrics", headers=headers, method="GET"), timeout=5) as response:
            payload = json.load(response)
    except (HTTPError, URLError, OSError, ValueError):
        return None
    data = payload.get("data") if isinstance(payload, dict) else None
    return data if isinstance(data, dict) else None


def fetch_literature_catalog(path: str) -> dict[str, Any]:
    """Proxy the internal literature graph without disclosing its credentials.

    The browser may only call this narrow public facade; the Neo4j endpoint and
    the Data API token remain loopback-only service configuration.
    """
    base_url = validate_loopback_http_url(
        os.getenv("FUSION_DATA_API_URL", "http://127.0.0.1:18100"), "Data API",
    )
    headers = {"X-Internal-Token": os.environ["DATA_API_TOKEN"]} if os.getenv("DATA_API_TOKEN") else {}
    try:
        with urlopen(Request(f"{base_url}{path}", headers=headers, method="GET"), timeout=20) as response:
            payload = json.load(response)
    except HTTPError as exc:
        if exc.code == 404:
            raise HTTPException(status_code=404, detail="Literature fusion was not found") from exc
        raise HTTPException(status_code=503, detail="Literature knowledge graph is unavailable") from exc
    except (URLError, OSError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="Literature knowledge graph is unavailable") from exc
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise HTTPException(status_code=503, detail="Literature knowledge graph returned an invalid response")
    return data


@app.get("/api/literature-fusions")
def literature_fusions(
    query: str = Query(default="", max_length=120),
    cancer: str = Query(default="", max_length=120),
    pathway: str = Query(default="", max_length=120),
    drug: str = Query(default="", max_length=120),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10_000),
) -> dict[str, Any]:
    params = {
        "query": query, "cancer": cancer, "pathway": pathway, "drug": drug,
        "limit": str(limit), "offset": str(offset),
    }
    encoded = "&".join(f"{quote(key)}={quote(value)}" for key, value in params.items() if value != "")
    return fetch_literature_catalog(f"/api/v1/literature-catalog/fusions?{encoded}")


@app.get("/api/literature-fusions/{gene_pair_id}")
def literature_fusion_profile(
    gene_pair_id: str,
    claim_query: str = Query(default="", max_length=160),
    claim_limit: int = Query(default=10, ge=1, le=50),
    claim_offset: int = Query(default=0, ge=0, le=100_000),
    article_limit: int = Query(default=10, ge=1, le=50),
    article_offset: int = Query(default=0, ge=0, le=100_000),
) -> dict[str, Any]:
    params = {
        "claim_query": claim_query,
        "claim_limit": str(claim_limit),
        "claim_offset": str(claim_offset),
        "article_limit": str(article_limit),
        "article_offset": str(article_offset),
    }
    encoded = "&".join(f"{quote(key)}={quote(value)}" for key, value in params.items() if value != "")
    return fetch_literature_catalog(
        f"/api/v1/literature-catalog/fusions/{quote(gene_pair_id, safe='|')}?{encoded}"
    )

@app.get("/api/daily-literature")
def daily_literature(limit: int = 12, offset: int = 0) -> dict[str, Any]:
    """Return screened PubMed updates; abstracts and excluded records stay private."""
    limit = max(1, min(limit, 50))
    offset = max(0, offset)
    database = Path(os.getenv(
        "LITERATURE_DAILY_DATABASE",
        ROOT / "results/literature-daily/daily_updates.sqlite",
    ))
    if not database.is_file():
        return {"papers": [], "total": 0, "last_updated": None}
    connection = sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    connection.create_function("normalized_publication_date", 1, normalized_publication_date)
    try:
        total = connection.execute(
            "SELECT COUNT(*) FROM daily_paper WHERE relevance_status LIKE '%RELEVANT'"
        ).fetchone()[0]
        columns = {row[1] for row in connection.execute("PRAGMA table_info(daily_paper)")}
        title_zh_select = "title_zh" if "title_zh" in columns else "'' AS title_zh"
        records = connection.execute(f"""
            SELECT pmid,doi,title,{title_zh_select},journal,publication_date,retrieved_at,
                   normalized_publication_date(publication_date) AS display_date,
                   relevance_reason,summary_en,summary_zh
            FROM daily_paper
            WHERE relevance_status LIKE '%RELEVANT'
            ORDER BY normalized_publication_date(publication_date) DESC, pmid DESC
            LIMIT ? OFFSET ?
        """, (limit, offset)).fetchall()
        updated = connection.execute(
            "SELECT MAX(ended_at) FROM daily_run WHERE status='COMPLETED'"
        ).fetchone()[0]
    finally:
        connection.close()
    papers = []
    for record in records:
        paper = dict(record)
        paper["relevance_reason"] = public_daily_relevance_reason(paper.get("relevance_reason"))
        papers.append(paper)
    metrics = fetch_literature_corpus_metrics()
    return {"papers": papers, "total": total, "last_updated": updated,
            "corpus_metrics": metrics, "metrics_source": "data_api_corpus_metrics" if metrics else "unavailable",
            "relevant_record_count": metrics.get("relevant_record_count") if metrics else None,
            "unique_paper_count": metrics.get("unique_paper_count") if metrics else None}


