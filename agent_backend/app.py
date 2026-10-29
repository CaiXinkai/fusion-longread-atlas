"""FastAPI service for the Pan-Cancer Fusion RNA Isoform Atlas agent."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from fusion_tools import FusionTools, extract_fusion_term


ROOT = Path(__file__).resolve().parents[1]
DATABASE = Path(os.getenv("FUSION_DATABASE", ROOT / "analysis/database/fusion_longread_core.sqlite"))
tools = FusionTools(DATABASE)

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


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=6000)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    language: Literal["zh", "en"] = "zh"
    history: list[Message] = Field(default_factory=list, max_length=12)


class Citation(BaseModel):
    label: str
    url: str


class ChatResponse(BaseModel):
    answer: str
    citations: list[Citation] = Field(default_factory=list)
    mode: Literal["agent", "deepseek", "local_llm", "local"]
    tools_used: list[str] = Field(default_factory=list)


TOOL_SCHEMAS = [
    {"type": "function", "name": "overview", "description": "Return database-level counts and release metadata.", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"type": "function", "name": "search_fusions", "description": "Search gene pairs and summarize cancer and normal evidence.", "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "cancer": {"type": "string"}, "min_cell_lines": {"type": "integer", "minimum": 0}, "normal_detected": {"type": ["boolean", "null"]}, "limit": {"type": "integer", "minimum": 1, "maximum": 25}}, "required": ["query", "cancer", "min_cell_lines", "normal_detected", "limit"], "additionalProperties": False}},
    {"type": "function", "name": "get_gene_pair", "description": "Get breakpoints and observations for an exact gene-pair ID or fusion name.", "parameters": {"type": "object", "properties": {"gene_pair_id": {"type": "string"}}, "required": ["gene_pair_id"], "additionalProperties": False}},
    {"type": "function", "name": "get_isoform", "description": "Get one exact isoform and its observations.", "parameters": {"type": "object", "properties": {"isoform_id": {"type": "string"}}, "required": ["isoform_id"], "additionalProperties": False}},
    {"type": "function", "name": "compare_isoforms", "description": "Compare up to ten exact isoform IDs.", "parameters": {"type": "object", "properties": {"isoform_ids": {"type": "array", "items": {"type": "string"}, "maxItems": 10}}, "required": ["isoform_ids"], "additionalProperties": False}},
    {"type": "function", "name": "methodology", "description": "Explain database scope and caveats.", "parameters": {"type": "object", "properties": {"topic": {"type": "string", "enum": ["overview", "normal", "sequence", "confidence"]}}, "required": ["topic"], "additionalProperties": False}},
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


def configured_mode() -> Literal["agent", "deepseek", "local_llm", "local"]:
    if os.getenv("OPENAI_API_KEY"):
        return "agent"
    if os.getenv("DEEPSEEK_API_KEY"):
        return "deepseek"
    if os.getenv("OLLAMA_ENABLED", "").lower() in {"1", "true", "yes"}:
        return "local_llm"
    return "local"


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "mode": configured_mode(), "database": tools.overview()}


@app.post("/api/chat", response_model=ChatResponse)
def chat(request: ChatRequest) -> ChatResponse:
    try:
        mode = configured_mode()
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

