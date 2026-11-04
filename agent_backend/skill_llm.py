"""Local Ollama/Qwen planner and evidence-grounded answer composer for Skills."""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from skill_executor import SkillExecutionError, SkillRegistry, validate_parameters


LOCAL_OLLAMA_URLS = {"http://127.0.0.1:11434", "http://localhost:11434"}
DETERMINISTIC_FAST_SKILLS = {
    "rank-isoforms", "rank-entities", "cancer-landscape", "gene-partners",
    "cell-line-profile", "splice-landscape", "evidence-quality",
    "cell-line-isoform-ranking", "evidence-summary", "research-brief",
    "compare-cell-lines", "cancer-context",
    "graph-neighborhood", "annotation-coverage", "literature-evidence",
    "literature-claim-search", "literature-research-brief", "semantic-aggregate",
}


class OllamaUnavailable(RuntimeError):
    pass


class DeepSeekClient:
    """OpenAI-compatible DeepSeek adapter for the bounded Hermes planner."""

    def __init__(self, timeout: float | None = None, retries: int | None = None):
        self.base_url = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
        parsed = urlparse(self.base_url)
        if parsed.scheme != "https" or parsed.hostname != "api.deepseek.com":
            raise ValueError("DeepSeek must use https://api.deepseek.com")
        self.api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
        if not self.api_key:
            raise ValueError("DEEPSEEK_API_KEY is not configured")
        self.model = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")
        self.timeout = float(timeout if timeout is not None else os.getenv("DEEPSEEK_TIMEOUT", "180"))
        self.retries = int(retries if retries is not None else os.getenv("DEEPSEEK_RETRIES", "0"))
        self.temperature = float(os.getenv("DEEPSEEK_TEMPERATURE", "0.1"))

    def chat(self, messages: list[dict[str, str]], response_schema: dict[str, Any] | None = None) -> str:
        prepared = list(messages)
        if response_schema is not None:
            prepared = [*prepared, {
                "role": "system",
                "content": "Return one JSON object matching this schema exactly: "
                + json.dumps(response_schema, ensure_ascii=False),
            }]
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": prepared,
            "stream": False,
            "temperature": self.temperature,
        }
        if response_schema is not None:
            payload["response_format"] = {"type": "json_object"}
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            request = Request(
                self.base_url + "/chat/completions",
                data=data,
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urlopen(request, timeout=self.timeout) as response:
                    result = json.load(response)
                choices = result.get("choices") if isinstance(result, dict) else None
                content = str((((choices or [{}])[0].get("message") or {}).get("content")) or "").strip()
                if not content:
                    raise OllamaUnavailable("DeepSeek returned an empty answer")
                if content.startswith("```"):
                    content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.IGNORECASE)
                return content.strip()
            except HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")[:500]
                if exc.code < 500 or attempt >= self.retries:
                    raise OllamaUnavailable(f"DeepSeek returned HTTP {exc.code}: {detail}") from exc
                last_error = exc
            except (URLError, TimeoutError, OSError, json.JSONDecodeError, KeyError, IndexError) as exc:
                last_error = exc
                if attempt >= self.retries:
                    break
            time.sleep(0.25 * (attempt + 1))
        raise OllamaUnavailable("Cannot connect to the DeepSeek service") from last_error


@dataclass(frozen=True)
class SkillPlan:
    skill: str | None
    arguments: dict[str, Any]
    source: str
    reason: str = ""


class OllamaClient:
    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        retries: int | None = None,
    ):
        self.base_url = (base_url or os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")).rstrip("/")
        if self.base_url not in LOCAL_OLLAMA_URLS:
            raise ValueError("Ollama must remain on localhost:11434")
        self.model = model or os.getenv("OLLAMA_MODEL", "qwen3:4b-instruct")
        self.timeout = float(timeout if timeout is not None else os.getenv("OLLAMA_TIMEOUT", "180"))
        self.retries = int(retries if retries is not None else os.getenv("OLLAMA_RETRIES", "1"))
        self.num_ctx = int(os.getenv("OLLAMA_NUM_CTX", "8192"))
        self.temperature = float(os.getenv("OLLAMA_TEMPERATURE", "0.1"))

    def request(self, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        request = Request(
            self.base_url + path,
            data=data,
            headers={"Content-Type": "application/json"} if data is not None else {},
            method="POST" if data is not None else "GET",
        )
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                with urlopen(request, timeout=self.timeout) as response:
                    result = json.load(response)
                if not isinstance(result, dict):
                    raise OllamaUnavailable("Ollama returned a non-object response")
                return result
            except HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")[:500]
                if exc.code < 500 or attempt >= self.retries:
                    raise OllamaUnavailable(f"Ollama returned HTTP {exc.code}: {detail}") from exc
                last_error = exc
            except (URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
                last_error = exc
                if attempt >= self.retries:
                    break
            time.sleep(0.25 * (attempt + 1))
        raise OllamaUnavailable("Cannot connect to the local Ollama service") from last_error

    def status(self) -> dict[str, Any]:
        response = self.request("/api/tags")
        names = [str(item.get("name", "")) for item in response.get("models", []) if isinstance(item, dict)]
        available = self.model in names if ":" in self.model else any(
            name.split(":")[0] == self.model for name in names
        )
        return {"reachable": True, "configured_model": self.model, "model_available": available, "installed_models": names}

    def chat(self, messages: list[dict[str, str]], response_schema: dict[str, Any] | None = None) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "think": False,
            "options": {"temperature": self.temperature, "num_ctx": self.num_ctx},
        }
        if response_schema is not None:
            payload["format"] = response_schema
        response = self.request("/api/chat", payload)
        message = response.get("message") or {}
        content = str(message.get("content") or "").strip()
        if not content:
            raise OllamaUnavailable("Ollama returned an empty answer")
        return content


PLANNER_SYSTEM = """You are the routing component for the Fusion Atlas.
Select exactly one Skill from the supplied compact catalog, or return skill=null when the question is outside the catalog.
Return only the requested JSON object. Never invent a Skill, parameter, identifier, SQL statement, command, URL, or file path.
Use empty strings, zero, null, and documented defaults when optional search filters are not requested.
Preserve gene-pair direction and exact entity identifiers."""

ANSWER_SYSTEM = """You are the evidence-grounded Fusion Atlas assistant.
Use only the supplied Skill result for database facts. Never invent counts, identifiers, citations, clinical meaning, or missing evidence.
Clearly distinguish gene pair, breakpoint, isoform, and sample-observation levels.
RECONSTRUCTED_FFPM is support_reads * 1,000,000 / mapped_reads and is not TPM, FPKM, or absolute expression.
High-confidence detection is not pathogenicity or clinical actionability. Absence from tested normal data is not proof of cancer specificity.
Reference-guided sequence is not experimental full-length validation. Do not give clinical diagnosis or treatment advice.
If the result is empty, incomplete, or an error, say so directly."""


class SkillModel:
    def __init__(self, registry: SkillRegistry, client: OllamaClient | None = None):
        self.registry = registry
        self.client = client or OllamaClient()
        self.max_result_chars = int(os.getenv("OLLAMA_MAX_RESULT_CHARS", "30000"))

    def planner_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "skill": {"type": ["string", "null"], "enum": [*self.registry.names(), None]},
                "reason": {"type": "string"},
            },
            "required": ["skill", "reason"],
            "additionalProperties": False,
        }

    @staticmethod
    def argument_schema(parameter_schema: dict[str, Any]) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "arguments": parameter_schema,
                "reason": {"type": "string"},
            },
            "required": ["arguments", "reason"],
            "additionalProperties": False,
        }

    def plan(
        self,
        question: str,
        language: str = "zh",
        history: list[dict[str, str]] | None = None,
        allow_fallback: bool = True,
    ) -> SkillPlan:
        # High-confidence research intents have closed, reviewed parameters and
        # deterministic formatters. Route them before Ollama so a busy shared
        # GPU cannot turn a simple read-only query into a 90-second timeout.
        fast_plan = fallback_plan(question, self.registry)
        if fast_plan.skill in DETERMINISTIC_FAST_SKILLS:
            return SkillPlan(
                fast_plan.skill, fast_plan.arguments, "deterministic", fast_plan.reason
            )
        lower_question = question.lower()
        custom_grouping = (
            any(token in lower_question for token in ("分组", "group by", "grouped by", "按测序平台", "by platform"))
            and any(token in lower_question for token in ("平均", "样本数", "计数", "average", "mean", "count", "sum"))
        )
        if fast_plan.skill is None and custom_grouping:
            return SkillPlan(None, {}, "nl2sql-candidate", "Custom aggregation is outside reviewed Skill parameters")
        catalog = self.registry.summaries()
        messages = [{"role": "system", "content": PLANNER_SYSTEM}]
        for item in (history or [])[-6:]:
            if item.get("role") in {"user", "assistant"}:
                messages.append({"role": item["role"], "content": str(item.get("content", ""))[:2000]})
        messages.append({
            "role": "user",
            "content": json.dumps({"language": language, "question": question, "skill_catalog": catalog}, ensure_ascii=False),
        })
        last_error: Exception | None = None
        selected_name: str | None = None
        selected_reason = ""
        for _ in range(2):
            try:
                raw = self.client.chat(messages, self.planner_schema())
                data = json.loads(raw)
                if not isinstance(data, dict) or set(data) != {"skill", "reason"}:
                    raise ValueError("Planner response has an invalid shape")
                selected_name = data["skill"]
                selected_reason = str(data["reason"])
                if selected_name is None:
                    return SkillPlan(None, {}, "ollama", str(data["reason"]))
                self.registry.get(selected_name)
                break
            except (OllamaUnavailable, json.JSONDecodeError, ValueError, SkillExecutionError) as exc:
                last_error = exc
                messages.append({"role": "system", "content": "The previous selection was invalid. Return one valid JSON selection using only the compact catalog."})
        if selected_name is not None:
            registered = self.registry.get(selected_name)
            argument_messages = [
                {"role": "system", "content": "Generate only the structured arguments for the already-selected Skill. Follow its closed parameter schema and do not add fields."},
                {"role": "user", "content": json.dumps({
                    "language": language,
                    "question": question,
                    "selected_skill": selected_name,
                    "skill_instructions": registered.definition.instructions,
                    "parameter_schema": registered.definition.metadata["parameters"],
                    "examples": registered.definition.metadata["examples"],
                }, ensure_ascii=False)},
            ]
            for _ in range(2):
                try:
                    raw = self.client.chat(
                        argument_messages,
                        self.argument_schema(registered.definition.metadata["parameters"]),
                    )
                    data = json.loads(raw)
                    if not isinstance(data, dict) or set(data) != {"arguments", "reason"}:
                        raise ValueError("Argument response has an invalid shape")
                    arguments = data["arguments"]
                    validate_parameters(arguments, registered.definition.metadata["parameters"])
                    reason = selected_reason + (f"; {data['reason']}" if data["reason"] else "")
                    return SkillPlan(selected_name, arguments, "ollama", reason)
                except (OllamaUnavailable, json.JSONDecodeError, ValueError, SkillExecutionError) as exc:
                    last_error = exc
                    argument_messages.append({"role": "system", "content": "The previous arguments were invalid. Return corrected arguments that exactly match the selected Skill schema."})
        if allow_fallback:
            return fallback_plan(question, self.registry)
        raise OllamaUnavailable("The local model could not produce a valid Skill plan") from last_error

    def answer(
        self,
        question: str,
        language: str,
        plan: SkillPlan,
        skill_output: dict[str, Any],
        history: list[dict[str, str]] | None = None,
        allow_fallback: bool = True,
    ) -> str:
        if plan.skill is None:
            return out_of_scope_answer(language)
        if plan.source == "deterministic" and plan.skill in DETERMINISTIC_FAST_SKILLS:
            return fallback_result_answer(language, plan.skill, skill_output, False)
        registered = self.registry.get(plan.skill)
        result_json = json.dumps(skill_output, ensure_ascii=False, separators=(",", ":"))
        truncated = len(result_json) > self.max_result_chars
        result_json = result_json[:self.max_result_chars]
        messages = [{"role": "system", "content": ANSWER_SYSTEM}]
        for item in (history or [])[-4:]:
            if item.get("role") in {"user", "assistant"}:
                messages.append({"role": item["role"], "content": str(item.get("content", ""))[:2000]})
        messages.append({
            "role": "user",
            "content": json.dumps({
                "requested_language": language,
                "question": question,
                "selected_skill": plan.skill,
                "skill_instructions": registered.definition.instructions,
                "evidence_boundaries": registered.definition.metadata["evidence_boundaries"],
                "skill_result_json": result_json,
                "result_truncated": truncated,
            }, ensure_ascii=False),
        })
        try:
            return self.client.chat(messages)
        except OllamaUnavailable:
            if allow_fallback:
                return fallback_result_answer(language, plan.skill, skill_output, truncated)
            raise


def fallback_plan(question: str, registry: SkillRegistry) -> SkillPlan:
    text = question.strip()
    lower = text.lower()
    available = set(registry.names())
    fusion = re.search(r"(?<![A-Za-z0-9])([A-Za-z0-9]+)\s*(?:--|::|[-–—:/|])\s*([A-Za-z0-9]+)(?![A-Za-z0-9])", text)
    abundance_cell = re.search(
        r"(?<![A-Za-z0-9-])([A-Za-z][A-Za-z0-9-]{1,30})(?:\s*细胞系)?\s*(?:中|内)",
        text, re.IGNORECASE,
    )
    if not abundance_cell:
        abundance_cell = re.search(
            r"(?<![A-Za-z0-9-])([A-Za-z][A-Za-z0-9-]{1,30})\s*细胞系",
            text, re.IGNORECASE,
        )
    abundance_intent = (
        ("isoform" in lower or "异构体" in lower)
        and any(token in lower for token in (
            "ffpm", "表达", "丰度", "abundance", "expression",
            "supporting reads", "support reads", "支持 reads",
        ))
        and any(token in lower for token in (
            "最高", "前", "top", "highest", "rank", "排名", "最多",
        ))
    )
    evidence_summary_intent = any(token in lower for token in (
        "证据摘要", "证据档案", "证据等级", "观测等级",
        "evidence summary", "evidence profile", "evidence tier",
    ))
    research_brief_intent = any(token in lower for token in (
        "研究简报", "综合证据", "研究摘要", "research brief",
        "integrated evidence", "research summary",
    ))
    if "research-brief" in available and research_brief_intent and fusion:
        return SkillPlan(
            "research-brief",
            {"gene_pair_id": f"{fusion.group(1).upper()}|{fusion.group(2).upper()}"},
            "fallback", "Matched integrated gene-pair research brief intent",
        )
    graph_intent = any(token in lower for token in (
        "证据图谱", "图谱关系", "知识图谱", "graph neighborhood",
        "evidence graph", "knowledge graph",
    ))
    literature_intent = any(token in lower for token in (
        "文献证据", "文献记录", "文献提及", "文献报道", "论文证据", "来源文献", "证据原句",
        "literature evidence", "literature mention", "reported in literature",
        "literature record", "source article", "paper evidence",
    ))
    typed_literature_intent = any(token in lower for token in (
        "功能研究", "功能实验", "样本检测", "机制研究", "临床关联", "治疗反应",
        "背景提及", "哪些是背景", "哪些进行了", "证据类型", "计算预测",
        "functional study", "functional assay", "sample detection", "mechanistic study",
        "clinical association", "evidence type", "background mention",
    ))
    if "literature-claim-search" in available and typed_literature_intent and fusion:
        requested = []
        for tokens, evidence_type in (
            (("功能研究", "功能实验", "functional"), "FUNCTIONAL_ASSAY"),
            (("样本检测", "sample detection"), "SAMPLE_DETECTION"),
            (("临床关联", "治疗反应", "clinical", "therapeutic"), "CLINICAL_ASSOCIATION"),
            (("计算预测", "computational"), "COMPUTATIONAL_PREDICTION"),
        ):
            if any(token in lower for token in tokens):
                requested.append(evidence_type)
        return SkillPlan(
            "literature-claim-search",
            {"gene_pair_id": f"{fusion.group(1).upper()}|{fusion.group(2).upper()}",
             "evidence_types": ",".join(requested), "polarity": None, "limit": 25},
            "fallback", "Matched typed literature-claim intent",
        )
    if "literature-evidence" in available and literature_intent and fusion:
        return SkillPlan(
            "literature-evidence",
            {"gene_pair_id": f"{fusion.group(1).upper()}|{fusion.group(2).upper()}", "limit": 25},
            "fallback", "Matched gene-pair literature evidence intent",
        )
    if "graph-neighborhood" in available and graph_intent and fusion:
        return SkillPlan(
            "graph-neighborhood",
            {"entity_type": "gene_pair", "entity_id": f"{fusion.group(1).upper()}|{fusion.group(2).upper()}", "limit": 50},
            "fallback", "Matched gene-pair evidence graph intent",
        )
    graph_gene = re.search(r"(?:around|for|查看|查询)\s+([A-Za-z][A-Za-z0-9-]{1,20})", text, re.IGNORECASE)
    if "graph-neighborhood" in available and graph_intent and graph_gene:
        return SkillPlan(
            "graph-neighborhood", {"entity_type": "gene", "entity_id": graph_gene.group(1).upper(), "limit": 50},
            "fallback", "Matched gene evidence graph intent",
        )
    if "annotation-coverage" in available and any(token in lower for token in (
        "外部注释", "domain 预测", "domain预测", "注释覆盖", "annotation coverage",
        "external annotation", "domain prediction",
    )):
        return SkillPlan("annotation-coverage", {}, "fallback", "Matched external annotation coverage intent")
    semantic_group = next((value for token, value in (
        ("按癌种", "cancer"), ("各癌种", "cancer"), ("by cancer", "cancer"),
        ("按细胞系", "cell_line"), ("各细胞系", "cell_line"), ("by cell line", "cell_line"),
        ("按平台", "platform"), ("by platform", "platform"),
        ("按项目", "project"), ("by project", "project"),
    ) if token in lower), None)
    semantic_entity = (
        "isoform" if "isoform" in lower or "异构体" in lower else
        "breakpoint" if "breakpoint" in lower or "断点" in lower else
        "gene_pair" if any(token in lower for token in ("gene pair", "gene_pair", "基因对", "融合")) else None
    )
    semantic_metric = (
        "sum_supporting_reads" if any(token in lower for token in ("支持 reads", "supporting reads", "reads总")) else
        "mean_reconstructed_ffpm" if any(token in lower for token in ("平均ffpm", "mean ffpm", "平均表达")) else
        "count_samples" if any(token in lower for token in ("样本数", "sample count")) else
        "count_cell_lines" if any(token in lower for token in ("细胞系数", "cell line count")) else
        "count_entities"
    )
    if "semantic-aggregate" in available and semantic_group and semantic_entity and any(
        token in lower for token in ("统计", "数量", "排名", "前", "最高", "count", "rank", "top")
    ):
        limit_match = re.search(r"(?:前\s*|top\s*)(\d{1,3})", lower)
        semantic_limit = min(100, max(1, int(limit_match.group(1)))) if limit_match else 20
        return SkillPlan(
            "semantic-aggregate",
            {"entity_level": semantic_entity, "group_by": [semantic_group],
             "metrics": [semantic_metric], "filters": [], "limit": semantic_limit},
            "fallback", "Matched declarative semantic aggregation intent",
        )
    if "evidence-summary" in available and evidence_summary_intent and fusion:
        return SkillPlan(
            "evidence-summary",
            {"entity_level": "gene_pair", "entity_id": f"{fusion.group(1).upper()}|{fusion.group(2).upper()}"},
            "fallback", "Matched gene-pair evidence summary intent",
        )
    if "cell-line-isoform-ranking" in available and abundance_cell and abundance_intent:
        if any(token in lower for token in ("supporting reads", "support reads", "支持 reads", "reads最多")):
            abundance_metric = "supporting_reads"
        elif any(token in lower for token in ("mean ffpm", "average ffpm", "平均ffpm", "平均 ffpm")):
            abundance_metric = "mean_ffpm"
        elif any(token in lower for token in ("max ffpm", "maximum ffpm", "最大ffpm", "最大 ffpm", "单个样本")):
            abundance_metric = "max_ffpm"
        else:
            abundance_metric = "pooled_ffpm"
        limit_match = re.search(r"前\s*(\d{1,2})|top\s*(\d{1,2})", lower)
        abundance_limit = 10
        if limit_match:
            abundance_limit = min(25, max(1, int(next(value for value in limit_match.groups() if value))))
        return SkillPlan(
            "cell-line-isoform-ranking",
            {"cell_line": abundance_cell.group(1), "metric": abundance_metric, "limit": abundance_limit},
            "fallback", "Matched within-cell-line isoform abundance ranking intent",
        )
    if "rank-isoforms" in available and (
        ("isoform" in lower or "异构体" in lower)
        and (
            re.search(r"最多.{0,8}细胞系", lower) is not None
            or re.search(r"细胞系.{0,8}最多", lower) is not None
            or any(token in lower for token in (
                "排名", "排行", "top isoform", "most cell lines",
                "largest number of cell lines",
            ))
        )
    ):
        return SkillPlan(
            "rank-isoforms", {"limit": 10}, "fallback",
            "Matched isoform cancer-cell-line ranking intent",
        )
    entity_ranking = any(token in lower for token in (
        "gene pair", "gene_pair", "基因对", "融合对", "breakpoint", "断点", "isoform", "异构体",
    ))
    if (
        "rank-entities" in available
        and entity_ranking
        and any(token in lower for token in ("前", "top", "排名", "复发", "最多", "recurrent", "highest"))
    ):
        entity = "breakpoint" if "breakpoint" in lower or "断点" in lower else ("isoform" if "isoform" in lower or "异构体" in lower else "gene_pair")
        metric = "supporting_reads" if any(token in lower for token in ("support", "reads", "支持序列", "支持 reads")) else ("cancer_samples" if "sample" in lower or "样本" in lower else "cancer_cell_lines")
        return SkillPlan("rank-entities", {"entity_level": entity, "metric": metric, "limit": 10}, "fallback", "Matched recurrent-entity ranking intent")
    if "splice-landscape" in available and any(token in lower for token in ("剪接类型", "splice type", "splice class", "splicing landscape")):
        return SkillPlan("splice-landscape", {"cancer": ""}, "fallback", "Matched splice landscape intent")
    if "evidence-quality" in available and any(token in lower for token in ("证据完整", "数据完整", "completeness", "coverage of annotation", "quality audit")):
        return SkillPlan("evidence-quality", {}, "fallback", "Matched evidence completeness intent")
    gene_match = re.search(r"(?<![A-Za-z0-9-])([A-Za-z][A-Za-z0-9-]{1,20})(?![A-Za-z0-9-])\s*(?:有哪些)?\s*(?:融合)?伙伴", text, re.IGNORECASE)
    if not gene_match:
        gene_match = re.search(r"(?:partners? of|partners? for)\s+([A-Za-z][A-Za-z0-9-]{1,20})\b", text, re.IGNORECASE)
    if "gene-partners" in available and gene_match:
        return SkillPlan("gene-partners", {"gene": gene_match.group(1).upper(), "limit": 25}, "fallback", "Matched gene partner intent")
    compare_cells = re.findall(
        r"(?<![A-Za-z0-9-])([A-Za-z][A-Za-z0-9-]{1,30})(?=\s*(?:和|与|、|,|versus|vs\.?))|"
        r"(?:和|与|、|,|versus|vs\.?)\s*([A-Za-z][A-Za-z0-9-]{1,30})",
        text, re.IGNORECASE,
    )
    compare_cell_names = []
    for pair in compare_cells:
        name = next((value for value in pair if value), "")
        if name and name.lower() not in {"compare", "comparison", "比较"} and name not in compare_cell_names:
            compare_cell_names.append(name)
    if (
        "compare-cell-lines" in available and len(compare_cell_names) >= 2
        and any(token in lower for token in ("比较", "对比", "compare", "versus", " vs"))
        and any(token in lower for token in ("细胞系", "cell line", "融合", "fusion", "图谱", "profile"))
    ):
        return SkillPlan(
            "compare-cell-lines", {"cell_lines": compare_cell_names[:5]},
            "fallback", "Matched comparative cell-line research intent",
        )
    cell_match = abundance_cell
    if not cell_match:
        cell_match = re.search(r"\b([A-Za-z][A-Za-z0-9-]{1,30})\b\s*细胞系", text, re.IGNORECASE)
    if not cell_match:
        cell_match = re.search(r"(?:in|profile)\s+([A-Za-z][A-Za-z0-9-]{1,30})\b", text, re.IGNORECASE)
    cell_count_intent = (
        any(token in lower for token in ("isoform", "异构体", "gene pair", "gene_pair", "breakpoint", "断点"))
        and any(token in lower for token in ("多少", "数量", "count", "how many"))
    )
    if "cell-line-profile" in available and cell_match and (
        any(token in lower for token in ("细胞系", "cell line", "fusion calls", "profile")) or cell_count_intent
    ):
        return SkillPlan("cell-line-profile", {"cell_line": cell_match.group(1), "limit": 25}, "fallback", "Matched cell-line profile intent")
    if "cancer-landscape" in available and any(token in lower for token in ("各癌种", "癌种分布", "cancer landscape", "cancer types", "by cancer")):
        return SkillPlan("cancer-landscape", {"cancer": "", "limit": 20}, "fallback", "Matched cancer landscape intent")
    cancer_context = re.search(r"\b([A-Z][A-Z0-9-]{1,15})\b", text)
    if (
        "cancer-context" in available and cancer_context
        and any(token in lower for token in ("癌种背景", "融合背景", "癌症背景", "cancer context", "fusion context"))
    ):
        limit_match = re.search(r"前\s*(\d{1,2})|top\s*(\d{1,2})", lower)
        context_limit = 10 if not limit_match else min(25, max(1, int(next(value for value in limit_match.groups() if value))))
        return SkillPlan(
            "cancer-context", {"cancer": cancer_context.group(1), "limit": context_limit},
            "fallback", "Matched exact cancer-context research intent",
        )
    if "atlas-overview" in available and any(token in lower for token in ("多少", "概况", "总数", "how many", "overview", "规模")):
        return SkillPlan("atlas-overview", {}, "fallback", "Matched database overview intent")
    if "methodology" in available:
        if any(token in lower for token in ("高置信", "致癌", "pathogenic", "confidence")):
            return SkillPlan("methodology", {"topic": "confidence"}, "fallback", "Matched confidence methodology intent")
        if any(token in lower for token in (
            "正常证据", "正常样本", "正常数据", "normal evidence", "cancer specific",
            "tested normal data", "normal data mean", "absence from normal",
        )):
            return SkillPlan("methodology", {"topic": "normal"}, "fallback", "Matched normal-evidence methodology intent")
        if any(token in lower for token in ("序列重建", "full-length", "全长", "reference-guided")):
            return SkillPlan("methodology", {"topic": "sequence"}, "fallback", "Matched sequence methodology intent")
        if any(token in lower for token in ("ffpm", "丰度如何计算", "how is abundance calculated")):
            return SkillPlan("methodology", {"topic": "ffpm"}, "fallback", "Matched reconstructed FFPM methodology intent")
    if "search-fusions" in available and fusion:
        query = f"{fusion.group(1)}--{fusion.group(2)}"
        return SkillPlan("search-fusions", {"query": query, "cancer": "", "min_cell_lines": 0, "normal_status": None, "limit": 10, "offset": 0}, "fallback", "Matched fusion-name search intent")
    return SkillPlan(None, {}, "fallback", "No deterministic Skill route matched")


def out_of_scope_answer(language: str) -> str:
    if language == "zh":
        return "这个问题目前不在已审核的数据库 Skill 范围内。可询问数据库规模、融合检索、研究简报、细胞系比较、癌种背景、复发排名、正常证据、重建 FFPM 或方法边界。"
    return "This question is outside the reviewed database Skills. Ask about atlas counts, fusion search, research briefs, cell-line comparisons, cancer contexts, recurrence rankings, normal evidence, reconstructed FFPM, or methodology."


def fallback_result_answer(language: str, skill: str, output: dict[str, Any], truncated: bool) -> str:
    data = output.get("data") if isinstance(output, dict) else None
    suffix = "（结果因长度受到截断。）" if truncated and language == "zh" else (" (The result was truncated.)" if truncated else "")
    if skill == "atlas-overview" and isinstance(data, dict):
        counts = data.get("counts", {})
        if language == "zh":
            return f"当前数据库包含 {counts.get('gene_pair', '未知')} 个 gene pair、{counts.get('breakpoint', '未知')} 个 breakpoint 和 {counts.get('isoform', '未知')} 个 isoform。{suffix}"
        return f"The current release contains {counts.get('gene_pair', 'unknown')} gene pairs, {counts.get('breakpoint', 'unknown')} breakpoints and {counts.get('isoform', 'unknown')} isoforms.{suffix}"
    if skill == "literature-evidence" and isinstance(data, dict):
        pair = data.get("gene_pair", {})
        label = pair.get("fusion_name") or pair.get("gene_pair_id") or "gene pair"
        mentions = data.get("mentions") or []
        mention_count = data.get("mention_count", len(mentions))
        source_count = data.get("distinct_source_record_count", 0)
        if not mentions:
            if language == "zh":
                return f"当前已导入的文献来源中未返回 {label} 的提及记录；这不代表文献或生物学上不存在。{suffix}"
            return f"No mentions of {label} were returned from the imported literature sources; this is not evidence of literature or biological absence.{suffix}"
        lines = []
        for index, item in enumerate(mentions[:10], 1):
            record = item.get("doi") or item.get("pmid") or item.get("source_record_id") or "unknown source"
            title = item.get("title") or "untitled"
            sentence = item.get("sentence") or ""
            decision = item.get("review_decision") or "UNKNOWN"
            licence = item.get("license") or item.get("source_license") or "unknown"
            lines.append(f"{index}. {record} | {title}\n   {sentence}\n   review={decision}; licence={licence}")
        if language == "zh":
            return (
                f"{label} 在当前导入文献中共有 {mention_count} 条提及，来自 {source_count} 个不同来源记录。"
                f"以下返回 {len(lines)} 条：\n" + "\n".join(lines)
                + "\nLITERATURE_MENTION 只表示来源句子提及该融合，不是存在性、功能、致病性或临床可操作性证据；AUTO_KEEP_MENTION 是规则过滤而非人工审核。"
                + suffix
            )
        return (
            f"{label} has {mention_count} imported literature mentions from {source_count} distinct source records; "
            f"{len(lines)} are returned below:\n" + "\n".join(lines)
            + "\nLITERATURE_MENTION records a source-sentence mention, not evidence of presence, function, pathogenicity, or clinical actionability; AUTO_KEEP_MENTION is rule-filtered, not human-reviewed."
            + suffix
        )
    if skill == "literature-claim-search" and isinstance(data, dict):
        pair = data.get("gene_pair", {})
        label = pair.get("fusion_name") or pair.get("gene_pair_id") or "gene pair"
        claims = data.get("claims") or []
        lines = []
        for index, item in enumerate(claims[:10], 1):
            typed = item.get("claim", {})
            source = item.get("doi") or item.get("pmid") or item.get("source_record_id") or "unknown source"
            lines.append(
                f"{index}. [{typed.get('evidence_type')}/{typed.get('discourse_role')}/"
                f"{typed.get('polarity')}] {source}: {item.get('sentence', '')}"
            )
        if language == "zh":
            return (
                f"{label} 返回 {data.get('candidate_count', len(claims))} 条文献Claim候选。"
                f"证据类型分布：{data.get('counts_by_evidence_type', {})}；"
                f"话语角色分布：{data.get('counts_by_discourse_role', {})}。\n"
                + ("\n".join(lines) if lines else "没有符合筛选条件的Claim。")
                + "\n这些分类是保守的规则候选，必须结合原句和原文审核；不得自动解释为功能、机制、致病性或临床证据。"
                + suffix
            )
        return (
            f"{label} returned {data.get('candidate_count', len(claims))} literature claim candidates. "
            f"Evidence types={data.get('counts_by_evidence_type', {})}; roles={data.get('counts_by_discourse_role', {})}.\n"
            + ("\n".join(lines) if lines else "No claims matched the filters.")
            + "\nThese are conservative rule-derived candidates that require source review."
            + suffix
        )
    if skill == "semantic-aggregate" and isinstance(data, dict):
        rows = data.get("rows") or []
        plan = data.get("query_plan") or {}
        lines = [f"{index}. " + ", ".join(f"{key}={value}" for key, value in row.items()) for index, row in enumerate(rows, 1)]
        if language == "zh":
            return (
                "声明式只读统计结果：\n" + ("\n".join(lines) if lines else "没有符合条件的记录。")
                + f"\n统计口径：entity={plan.get('entity_level')}，group_by={plan.get('group_by')}，"
                f"metrics={plan.get('metrics')}，filters={plan.get('filters')}。"
                "这些是当前数据库收录观测，不是人群患病率、富集、因果或临床结论。" + suffix
            )
        return (
            "Declarative read-only aggregate:\n" + ("\n".join(lines) if lines else "No rows matched.")
            + f"\nScope: entity={plan.get('entity_level')}, group_by={plan.get('group_by')}, "
            f"metrics={plan.get('metrics')}, filters={plan.get('filters')}. "
            "These are represented database observations, not prevalence, enrichment, causality, or clinical evidence."
            + suffix
        )
    if skill == "rank-isoforms" and isinstance(data, list) and data:
        top = data[0]
        if language == "zh":
            return (
                f"在癌症队列中，出现于最多不同非空细胞系的 isoform 是 "
                f"{top.get('isoform_id', '未知')}，共 {top.get('cancer_cell_line_count', '未知')} 个细胞系。"
                f"该排名是数据库观测计数，不代表表达量、人群患病率或临床重要性。{suffix}"
            )
        return (
            f"In the cancer cohort, the isoform observed across the most distinct non-empty cell lines is "
            f"{top.get('isoform_id', 'unknown')} ({top.get('cancer_cell_line_count', 'unknown')} cell lines). "
            f"This observational ranking is not expression, population prevalence, or clinical significance.{suffix}"
        )
    if skill == "rank-entities" and isinstance(data, list):
        ranking = output.get("meta", {}).get("ranking", {})
        level = ranking.get("entity_level", "entity")
        metric = ranking.get("metric", "ranking_value")
        key = {"gene_pair": "fusion_name", "breakpoint": "breakpoint_id", "isoform": "isoform_id"}.get(level, "fusion_name")
        if not data:
            return "没有符合条件的排名结果。" if language == "zh" else "No entities matched the ranking criteria."
        lines = [f"{index}. {row.get(key) or row.get(level + '_id', '未知')}: {row.get('ranking_value', '未知')}" for index, row in enumerate(data, 1)]
        if language == "zh":
            metric_label = {"cancer_cell_lines": "不同癌症细胞系数", "cancer_samples": "癌症样本数", "supporting_reads": "支持 reads 总数"}.get(metric, metric)
            return f"按{metric_label}降序排列的 {level} 如下：\n" + "\n".join(lines) + f"\n这是数据库观测排名，不代表表达量、人群患病率、致病性或临床意义。{suffix}"
        return f"{level} ranked by {metric}:\n" + "\n".join(lines) + f"\nThis observational ranking does not establish expression, population prevalence, pathogenicity, or clinical significance.{suffix}"
    if skill == "cancer-landscape" and isinstance(data, list):
        lines = [f"{row.get('cancer')}: samples={row.get('sample_count')}, cell lines={row.get('cell_line_count')}, gene pairs={row.get('gene_pair_count')}, breakpoints={row.get('breakpoint_count')}, isoforms={row.get('isoform_count')}" for row in data]
        prefix = "当前数据库的癌种图谱：" if language == "zh" else "Cancer landscape in the current database:"
        boundary = "这些是数据库收录计数，不是人群患病率或富集分析。" if language == "zh" else "These are represented database counts, not population prevalence or enrichment."
        return prefix + "\n" + "\n".join(lines) + "\n" + boundary + suffix
    if skill == "gene-partners" and isinstance(data, list):
        lines = [f"{index}. {row.get('fusion_name')}: partner={row.get('partner_gene')}, cell lines={row.get('cancer_cell_line_count')}, samples={row.get('cancer_sample_count')}" for index, row in enumerate(data, 1)]
        prefix = "方向保留的融合伙伴结果：" if language == "zh" else "Direction-preserving fusion partners:"
        return prefix + ("\n" + "\n".join(lines) if lines else ("未找到精确基因符号对应的融合伙伴。" if language == "zh" else " No exact gene-symbol partners were found.")) + suffix
    if skill == "cell-line-profile" and isinstance(data, dict):
        samples, fusions, counts = data.get("samples", []), data.get("fusions", []), data.get("counts", {})
        lines = [f"{index}. {row.get('fusion_name')}: samples={row.get('sample_count')}, supporting_reads={row.get('supporting_reads')}" for index, row in enumerate(fusions, 1)]
        if language == "zh":
            summary = (f"规范化细胞系名称匹配到 {counts.get('sample_count', len(samples))} 个癌症样本，"
                       f"观测到 {counts.get('gene_pair_count', 0)} 个 gene pair、{counts.get('breakpoint_count', 0)} 个 breakpoint "
                       f"和 {counts.get('isoform_count', 0)} 个 distinct isoform。")
            return summary + "\n" + ("\n".join(lines) if lines else "未找到融合观测。") + "\n这些计数仅代表数据库中该细胞系样本的观测。" + suffix
        summary = (f"The normalized cell-line name matched {counts.get('sample_count', len(samples))} cancer samples with "
                   f"{counts.get('gene_pair_count', 0)} gene pairs, {counts.get('breakpoint_count', 0)} breakpoints and "
                   f"{counts.get('isoform_count', 0)} distinct isoforms.")
        return summary + "\n" + ("\n".join(lines) if lines else "No fusion observations were found.") + "\nThese counts cover only represented database samples for this cell line." + suffix
    if skill == "splice-landscape" and isinstance(data, list):
        lines = [f"{row.get('splice_type')}: isoforms={row.get('isoform_count')}, samples={row.get('cancer_sample_count')}, cell lines={row.get('cancer_cell_line_count')}" for row in data]
        prefix = "Fusion isoform 剪接类型分布：" if language == "zh" else "Fusion isoform splice-class landscape:"
        return prefix + "\n" + "\n".join(lines) + suffix
    if skill == "evidence-summary" and isinstance(data, dict):
        label = data.get("isoform_id") or data.get("breakpoint_id") or data.get("fusion_name") or data.get("gene_pair_id") or "entity"
        if language == "zh":
            return (
                f"{label} 的透明观测证据档案为 {data.get('evidence_tier')}："
                f"覆盖 {data.get('cancer_sample_count')} 个癌症样本、"
                f"{data.get('cancer_cell_line_count')} 个细胞系和 {data.get('cancer_type_count')} 个癌种标签；"
                f"支持 reads 总数为 {data.get('total_support_reads')}，pooled RECONSTRUCTED_FFPM="
                f"{data.get('pooled_reconstructed_ffpm')}；观测广度为 {data.get('observational_breadth')}，"
                f"证据完整性为 {data.get('evidence_completeness')}，正常背景状态为 "
                f"{data.get('normal_evidence_status')}。该等级只概括当前数据库的观测广度与"
                f"技术证据完整性，不是致病性、致癌性、功能验证或临床等级。{suffix}"
            )
        return (
            f"{label} has transparent observational profile {data.get('evidence_tier')}: "
            f"{data.get('cancer_sample_count')} cancer samples, {data.get('cancer_cell_line_count')} cell lines, "
            f"and {data.get('cancer_type_count')} cancer labels; total support reads={data.get('total_support_reads')}, "
            f"pooled RECONSTRUCTED_FFPM={data.get('pooled_reconstructed_ffpm')}; breadth={data.get('observational_breadth')}, "
            f"completeness={data.get('evidence_completeness')}, normal background={data.get('normal_evidence_status')}. "
            f"This is not a pathogenicity, oncogenicity, functional-validation, or clinical grade.{suffix}"
        )
    if skill == "research-brief" and isinstance(data, dict):
        identity = data.get("identity", {})
        evidence = data.get("evidence_profile") or {}
        structure = data.get("structural_summary", {})
        cancers = data.get("cancer_contexts", [])
        normal = data.get("normal_background", [])
        cancer_text = ", ".join(
            f"{row.get('cancer')} ({row.get('sample_count')} samples/{row.get('cell_line_count')} cell lines)"
            for row in cancers[:5]
        ) or "none represented"
        normal_text = ", ".join(
            f"{row.get('evidence_status')}={row.get('isoform_count')}" for row in normal
        ) or "not annotated"
        label = identity.get("fusion_name") or identity.get("gene_pair_id") or "gene pair"
        if language == "zh":
            return (
                f"{label} 研究简报：观测证据等级为 {evidence.get('evidence_tier')}，覆盖 "
                f"{evidence.get('cancer_sample_count')} 个癌症样本、{evidence.get('cancer_cell_line_count')} 个细胞系；"
                f"结构层包含 {structure.get('breakpoint_count')} 个 breakpoint 和 {structure.get('isoform_count')} 个 isoform。\n"
                f"主要数据库癌种背景：{cancer_text}。\n正常背景状态：{normal_text}。\n"
                f"这些结果仅整合当前版本的数据库观测；不构成致病性、致癌机制、功能验证、癌种特异性或临床等级。{suffix}"
            )
        return (
            f"Research brief for {label}: observational tier={evidence.get('evidence_tier')}, "
            f"covering {evidence.get('cancer_sample_count')} cancer samples and {evidence.get('cancer_cell_line_count')} cell lines; "
            f"{structure.get('breakpoint_count')} breakpoints and {structure.get('isoform_count')} isoforms.\n"
            f"Represented cancer contexts: {cancer_text}.\nNormal-background states: {normal_text}.\n"
            f"This integrates observations in the current release only and does not establish pathogenicity, mechanism, functional validation, cancer specificity, or clinical grade.{suffix}"
        )
    if skill == "compare-cell-lines" and isinstance(data, dict):
        profiles = data.get("profiles", [])
        overlaps = data.get("pairwise_gene_pair_overlap", [])
        lines = [
            f"{row.get('requested_cell_line')}: samples={row.get('sample_count')}, gene pairs={row.get('gene_pair_count')}, "
            f"breakpoints={row.get('breakpoint_count')}, isoforms={row.get('isoform_count')}"
            for row in profiles
        ]
        overlap_lines = [
            f"{row.get('left')} vs {row.get('right')}: shared gene pairs={row.get('shared_gene_pair_count')}, "
            f"left-only={row.get('left_only_gene_pair_count')}, right-only={row.get('right_only_gene_pair_count')}"
            for row in overlaps
        ]
        if language == "zh":
            return ("细胞系数据库观测比较：\n" + "\n".join(lines + overlap_lines)
                    + "\n比较仅覆盖数据库收录的癌症样本；独有或共享观测不等于细胞系特异性、机制或临床意义。" + suffix)
        return ("Cell-line database observation comparison:\n" + "\n".join(lines + overlap_lines)
                + "\nThis covers represented cancer samples only; unique or shared observations do not establish cell-line specificity, mechanism, or clinical significance." + suffix)
    if skill == "cancer-context" and isinstance(data, dict):
        top = data.get("top_recurrent_gene_pairs", [])
        lines = [
            f"{index}. {row.get('fusion_name')}: samples={row.get('sample_count')}, cell lines={row.get('cell_line_count')}, supporting_reads={row.get('supporting_reads')}"
            for index, row in enumerate(top, 1)
        ]
        if language == "zh":
            return (f"{data.get('cancer')} 在当前数据库中覆盖 {data.get('sample_count')} 个样本和 {data.get('cell_line_count')} 个细胞系；"
                    f"仅出现在该数据库癌种标签的 gene pair 有 {data.get('database_restricted_gene_pair_count')} 个。\n"
                    + "\n".join(lines) + "\n“数据库限定”不等于生物学癌种特异性；这些计数也不是人群患病率或富集分析。" + suffix)
        return (f"{data.get('cancer')} is represented by {data.get('sample_count')} samples and {data.get('cell_line_count')} cell lines; "
                f"{data.get('database_restricted_gene_pair_count')} gene pairs are restricted to this database cancer label.\n"
                + "\n".join(lines) + "\nDatabase-restricted does not establish biological cancer specificity; counts are not prevalence or enrichment." + suffix)
    if skill == "graph-neighborhood" and isinstance(data, dict):
        node = data.get("node", {})
        nodes = data.get("nodes", [])
        edges = data.get("edges", [])
        annotations = data.get("neighborhood_annotations", data.get("external_annotations", []))
        annotation_scope = data.get("annotation_scope", {})
        query_scope = data.get("query_scope", {})
        evidence = data.get("evidence_summary") or {}
        structure = data.get("structural_summary") or {}
        normal = data.get("normal_background") or []
        labels = {
            (item.get("node_type"), item.get("node_id")): item.get("label", item.get("node_id"))
            for item in nodes
        }
        by_provenance: dict[str, int] = {}
        for edge in edges:
            provenance = str(edge.get("provenance", "unknown"))
            by_provenance[provenance] = by_provenance.get(provenance, 0) + 1
        edge_summary = ", ".join(f"{key}={value}" for key, value in sorted(by_provenance.items())) or "none"
        edge_lines = []
        for index, edge in enumerate(edges, 1):
            source = labels.get(
                (edge.get("source_type"), edge.get("source_id")), edge.get("source_id")
            )
            target = labels.get(
                (edge.get("target_type"), edge.get("target_id")), edge.get("target_id")
            )
            if source != edge.get("source_id"):
                source = f"{source} ({edge.get('source_id')})"
            if target != edge.get("target_id"):
                target = f"{target} ({edge.get('target_id')})"
            edge_lines.append(
                f"{index}. [{edge.get('source_type')}] {source} --{edge.get('edge_type')}--> "
                f"[{edge.get('target_type')}] {target} (provenance={edge.get('provenance')})"
            )
        annotation_lines = [
            f"- [{item.get('entity_type')}] {item.get('entity_id')}: "
            f"{item.get('annotation_type')}={item.get('annotation_value')} "
            f"(source={item.get('source_name')} {item.get('source_version')}, "
            f"evidence={item.get('evidence_level')})"
            for item in annotations
        ]
        normal_text = ", ".join(
            f"{item.get('evidence_status')}={item.get('isoform_count')}"
            for item in normal
        ) or "none"
        if language == "zh":
            sections = [
                f"{node.get('label', node.get('node_id'))} 的有界证据图谱返回 {len(nodes)} 个节点、{len(edges)} 条关系"
                f"（最大深度 {query_scope.get('max_depth', 1)}，{edge_summary}）。",
                "关系明细：\n" + ("\n".join(edge_lines) if edge_lines else "无返回关系。"),
            ]
            if evidence:
                sections.append(
                    "观测证据摘要："
                    f"癌症样本={evidence.get('cancer_sample_count')}，"
                    f"细胞系={evidence.get('cancer_cell_line_count')}，"
                    f"癌种标签={evidence.get('cancer_type_count')}，"
                    f"breakpoint={structure.get('breakpoint_count')}，"
                    f"isoform={structure.get('isoform_count')}，"
                    f"正常背景={normal_text}。"
                )
            status = annotation_scope.get("status", "UNKNOWN")
            sections.append(
                f"注释覆盖：status={status}，中心节点注释="
                f"{annotation_scope.get('direct_annotation_count', len(data.get('external_annotations', [])))}，"
                f"返回邻域注释={len(annotations)}，"
                f"数据库已导入注释={annotation_scope.get('database_annotation_count', 'unknown')}。"
            )
            if annotation_lines:
                sections.append("邻域注释明细：\n" + "\n".join(annotation_lines))
            sections.append(
                "图谱连接只表示数据库层级、收录观测或已导入注释，不构成因果、功能、"
                "致病性或临床证据；NOT_IMPORTED 或邻域无注释均不代表生物学阴性。"
                "若需综合科研解释，请询问该融合的“研究简报”。" + suffix
            )
            return "\n\n".join(sections)
        sections = [
            f"The bounded evidence graph for {node.get('label', node.get('node_id'))} returns "
            f"{len(nodes)} nodes and {len(edges)} edges (maximum depth {query_scope.get('max_depth', 1)}; {edge_summary}).",
            "Relationships:\n" + ("\n".join(edge_lines) if edge_lines else "No relationships were returned."),
        ]
        if evidence:
            sections.append(
                "Observational summary: "
                f"cancer samples={evidence.get('cancer_sample_count')}, "
                f"cell lines={evidence.get('cancer_cell_line_count')}, "
                f"cancer labels={evidence.get('cancer_type_count')}, "
                f"breakpoints={structure.get('breakpoint_count')}, "
                f"isoforms={structure.get('isoform_count')}, normal background={normal_text}."
            )
        sections.append(
            f"Annotation coverage: status={annotation_scope.get('status', 'UNKNOWN')}, "
            f"centre annotations={annotation_scope.get('direct_annotation_count', len(data.get('external_annotations', [])))}, "
            f"returned-neighborhood annotations={len(annotations)}, "
            f"database annotations={annotation_scope.get('database_annotation_count', 'unknown')}."
        )
        if annotation_lines:
            sections.append("Neighborhood annotation records:\n" + "\n".join(annotation_lines))
        sections.append(
            "Connectivity records hierarchy, represented observations, or imported annotations and is not causal, "
            "functional, pathogenic, or clinical evidence. NOT_IMPORTED or no annotation in this neighborhood is not "
            "a biological negative. Ask for the fusion research brief when a narrative synthesis is needed." + suffix
        )
        return "\n\n".join(sections)
    if skill == "annotation-coverage" and isinstance(data, dict):
        status = data.get("domain_prediction_status")
        if language == "zh":
            return (f"当前已登记 {data.get('source_count')} 个外部注释来源、{data.get('annotation_count')} 条注释；"
                    f"domain 预测状态为 {status}。覆盖率只统计已导入且带版本来源的记录；零覆盖不代表生物学缺失。{suffix}")
        return (f"The current release registers {data.get('source_count')} external sources and {data.get('annotation_count')} annotations; "
                f"domain prediction status is {status}. Coverage counts only imported versioned records; zero coverage is not biological absence.{suffix}")
    if skill == "evidence-quality" and isinstance(data, dict):
        if language == "zh":
            return (f"证据完整性：癌症样本 {data.get('cancer_samples')}，其中 {data.get('cancer_samples_with_mapped_reads')} 个有 mapped_reads；"
                    f"isoform 共 {data.get('isoforms')}，{data.get('isoforms_with_sequence')} 个有序列，{data.get('isoforms_with_normal_annotation')} 个有正常证据注释，"
                    f"其中 {data.get('exact_normal_isoforms')} 个在正常数据中有精确 isoform 匹配。完整性表示字段或注释可用性，不等于生物学正确性或临床有效性。{suffix}")
        return (f"Evidence completeness: {data.get('cancer_samples_with_mapped_reads')}/{data.get('cancer_samples')} cancer samples have mapped-read denominators; "
                f"{data.get('isoforms_with_sequence')}/{data.get('isoforms')} isoforms have sequences; {data.get('isoforms_with_normal_annotation')}/{data.get('isoforms')} have normal annotations. "
                f"Completeness is availability, not biological accuracy or clinical validity.{suffix}")
    if skill == "cell-line-isoform-ranking" and isinstance(data, list):
        ranking = output.get("meta", {}).get("ranking", {})
        cell_line = ranking.get("cell_line", "the requested cell line")
        metric = ranking.get("metric", "pooled_ffpm")
        if not data:
            return (f"未找到精确名称为 {cell_line} 且可计算 RECONSTRUCTED_FFPM 的 isoform 观测。" if language == "zh" else f"No isoform observations with calculable RECONSTRUCTED_FFPM were found for the exact cell-line name {cell_line}.")
        metric_column = {
            "pooled_ffpm": "pooled_reconstructed_ffpm",
            "mean_ffpm": "mean_reconstructed_ffpm",
            "max_ffpm": "max_reconstructed_ffpm",
            "supporting_reads": "supporting_reads",
        }.get(metric, "pooled_reconstructed_ffpm")
        lines = [
            f"{index}. {row.get('isoform_id')}: {metric_column}={row.get(metric_column)}, "
            f"samples={row.get('observed_sample_count')}, supporting_reads={row.get('supporting_reads')}"
            for index, row in enumerate(data, 1)
        ]
        top = data[0]
        if language == "zh":
            return (f"在规范化名称匹配的 {cell_line} 癌症细胞系样本中，按 {metric_column} 降序排名如下：\n"
                    + "\n".join(lines) + "\n"
                    f"第一名是 {top.get('isoform_id')}，该指标值为 {top.get(metric_column)}。"
                    f"这里的“表达最高”仅指重建融合丰度指标，不是 TPM、FPKM、绝对表达量或跨流程归一化结果。{suffix}")
        return (f"Within normalized-name-matched {cell_line} cancer-cell-line samples, isoforms ranked by {metric_column} are:\n"
                + "\n".join(lines) + "\n"
                f"The top isoform is {top.get('isoform_id')} ({metric_column}={top.get(metric_column)}). "
                f"This is reconstructed fusion abundance, not TPM, FPKM, absolute expression, or cross-pipeline normalization.{suffix}")
    if language == "zh":
        return f"本地模型暂时不可用；Skill `{skill}` 已完成查询，但需要模型恢复后生成自然语言解释。{suffix}"
    return f"The local model is temporarily unavailable. Skill `{skill}` completed, but natural-language interpretation requires the model.{suffix}"
