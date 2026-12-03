"""Bounded plan-execute-observe-replan runtime for the PC-FRIA prototype.

The design follows useful Potato/Hermes runtime ideas (iterative tool use,
observable progress and evidence-grounded synthesis) without copying
potato-specific adapters or giving the model direct database, shell,
filesystem or network access.
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid
import hashlib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from research_planner import LEGACY_GENE_ALIASES, ResearchPlanner, clarification_for_question, refusal_for_question
from data_api.semantic_audit import write_runtime_audit_event
from citation_verification import verify_and_sanitize
from answer_grounding import verify_answer_grounding
from neurosymbolic_runtime import (
    constrain_answer,
    evidence_contract,
    filter_observations_for_synthesis,
)
from skill_agent import citations_from_output
from skill_executor import SkillExecutionError, SkillExecutor, SkillRegistry
from skill_llm import DeepSeekClient, OllamaClient, OllamaUnavailable


FUSION = re.compile(r"(?<![A-Za-z0-9])([A-Za-z0-9]+)\s*(?:--|::|[-–—:/|／])\s*([A-Za-z0-9]+)(?![A-Za-z0-9])")


@dataclass(frozen=True)
class RuntimeAction:
    action: str
    skill: str | None = None
    arguments: dict[str, Any] = field(default_factory=dict)
    purpose: str = ""
    answer: str = ""


@dataclass
class RuntimeEvent:
    step: int
    kind: str
    status: str
    skill: str | None = None
    purpose: str = ""
    duration_ms: float | None = None
    error_code: str | None = None


@dataclass
class HermesTurn:
    answer: str
    request_id: str
    tools_used: list[str]
    citations: list[dict[str, str]]
    events: list[RuntimeEvent]
    status: str
    data_releases: list[str] = field(default_factory=list)
    evidence_package: dict[str, Any] = field(default_factory=dict)


RUNTIME_SYSTEM = """You are the bounded research planner for the PC-FRIA Fusion Atlas.
Work through a scientific question by repeatedly choosing one reviewed Skill, observing its result, and then choosing the next useful Skill or producing the final answer.
Use only supplied observations for database and literature facts. Do not invent citations, experiments, mechanisms, clinical meaning, or missing values.
Route structured Atlas questions to semantic-plan when possible: it is the audited general read-only statistics interface for catalog-defined counts, rankings, grouping and equality filters. semantic-aggregate remains available for legacy simple statistics. Route exact global totals or newest daily-literature events to semantic-query. Route explicit graph-neighborhood questions to graph-neighborhood, paragraph-level literature questions to fusion-rag-search or literature Skills, and single fusion details to the dedicated entity Skills.
Never write SQL, Cypher, shell code, file paths, or an unreviewed query expression in a Skill argument. If the requested metric, denominator, entity level, date scope, or biological term is genuinely ambiguous, choose clarify rather than guessing. A statement that a record is absent must be based on a returned zero/absence result, not on a failed Skill call.
Distinguish atlas observations, literature claim candidates, and reviewed evidence. A rule-derived claim is not a verified experiment.
When a `neurosymbolic_evidence_contract` is supplied, it is a deterministic constraint: only PRIMARY_EVIDENCE supports direct conclusions; CONTEXT_EVIDENCE is background or hypothesis only; never use AUDIT_ONLY claims; claims without a valid graph layer are automatically AUDIT_ONLY; preserve primary-evidence conflicts rather than reconciling them.
Do not repeat a tool call with the same arguments. Use at most the remaining number of calls.
Your only control actions are execute, revise, clarify, degrade and final. ``execute`` submits one reviewed Skill request. ``revise`` is permitted only after a returned machine-readable catalog error and must submit a corrected semantic-plan; it is not permission to write SQL/Cypher. ``clarify`` asks one concise question collecting all missing scope. ``degrade`` ends the turn with the best retrieved result and an explicit boundary. ``final`` ends with an evidence-grounded answer. The purpose is a short user-visible action label, never private chain-of-thought.
For semantic-plan, use only the entity levels, metrics, dimensions and filter fields advertised by its Skill metadata. Never write SQL, Cypher, shell text, file paths or invented columns. For a request for the leading fusion within each cancer (or other group), include entity_id in group_by and use per_group_limit=1; grouping only by cancer answers a different coverage question. If a metric, denominator or scope is missing, ask one clarification that collects all missing values.
For literature synthesis, count independent DOI/PMID/source studies before Claim sentences; keep Atlas observations and literature studies separate.
Lead with the answer, use natural labels instead of schema keys, and state only limitations that affect the conclusion.
If evidence is insufficient, say exactly what is missing. Do not give treatment advice."""

SYNTHESIS_SYSTEM = """You are the evidence synthesis writer for the PC-FRIA Fusion Atlas.
Write the final answer now; do not request or name another tool. Use only the supplied observations.
Give a direct, readable scientific answer to the user's actual question rather than a generic database report.
Prioritize paragraph-level passages returned by fusion-rag-search, but distinguish original experiments,
case reports, reviews, background statements and automatically extracted claims. Group repeated passages by
independent DOI/PMID. Explain what the evidence supports, whether sources agree, and what cannot be inferred.
Keep Atlas observations separate from literature conclusions. When the question asks which Atlas entities have external evidence, name an entity as evidence-supported only when the normalized fusion/gene-pair identifier is present in both the Atlas observation and returned literature evidence. If there is no such overlap, say that no individual Atlas entity could be linked to the retrieved literature; do not turn a pathway-wide enrichment statement into entity-specific evidence. Preserve DOI/PMID citations found in the evidence.
Every factual literature conclusion must end with one or more exact references in the form [Claim ID: <returned claim_id>]. Never invent or paraphrase a Claim ID. Statements without a returned Claim ID must be explicitly described as an interpretation or left out.
Do not assert an intact kinase domain, retained/complete ORF, in-frame product, or absence of frameshift unless the observation contains sequence_validation.status=VERIFIED together with the relevant FASTA, annotation, ORF and domain artifacts. Otherwise say that sequence validation is pending or unavailable.
Never claim that vector similarity, graph proximity or an automatic review label proves causality or clinical utility.
Write for a biomedical researcher who has never seen the database schema. Translate every enum, field name and
internal identifier into ordinary language; never print raw values such as OBSERVATIONAL_TIER_B,
REPLICATED_SAMPLE_CONTEXT, NOT_DETECTED_IN_TESTED_NORMAL_DATA, SAMPLE_DETECTION, AUTO_KEEP_MENTION,
review_status or run_id. Do not place internal keys in parentheses after the translation.
Use compact Markdown tables for the Atlas overview, evidence-type comparison, and three or more comparable studies.
Keep prose focused on scientific findings. Put caveats together once in a final section named “证据边界” or
“Evidence boundaries”; do not repeat a warning after every paragraph or bullet. Use numbered points for prose
findings and place a Markdown divider (`---`) between major sections. For every Chinese bullet or numbered finding,
begin with a short, content-specific bold label such as `- **检测范围：** 具体内容`; never print the generic words
“总结词” and do not write long unlabelled
bullets. In Chinese, describe a negative normal-data
observation exactly as “在本数据库收集的正常数据中未检测出该融合”; do not append a cancer-specificity warning.
Do not give treatment advice.
When a `neurosymbolic_evidence_contract` is supplied, it is a deterministic
constraint: only PRIMARY_EVIDENCE supports direct conclusions; describe
CONTEXT_EVIDENCE only as background/hypothesis; never use AUDIT_ONLY claims;
unlayered claims have already been downgraded to AUDIT_ONLY; and preserve any
listed primary-evidence conflicts rather than reconciling them.
Return only the requested JSON object."""


ZH_INTERNAL_TERMS = {
    "OBSERVATIONAL_TIER_A": "跨癌种重复观察",
    "OBSERVATIONAL_TIER_B": "多个样本或细胞系中的重复观察",
    "OBSERVATIONAL_TIER_C": "单一样本环境中的观察",
    "OBSERVATIONAL_LIMITED": "信息有限的观察",
    "REPLICATED_SAMPLE_CONTEXT": "在重复样本环境中观察到",
    "COMPLETE": "信息较完整",
    "NOT_DETECTED_IN_TESTED_NORMAL_DATA": "在当前纳入的正常组织数据中未检出",
    "DETECTED_EXACT_ISOFORM": "在正常组织数据中检出完全匹配的转录本",
    "RELATED_EVIDENCE_ONLY": "只有相关的正常组织背景信息",
    "SAMPLE_DETECTION": "样本检测",
    "CLINICAL_ASSOCIATION": "临床关联",
    "FUNCTIONAL_ASSAY": "功能实验",
    "COMPUTATIONAL_PREDICTION": "计算预测",
    "LITERATURE_MENTION": "一般文献提及",
    "AUTO_KEEP_MENTION": "自动保留的文献提及",
    "CANDIDATE": "自动筛选候选",
    "AUTHOR_RESULT": "作者报告的结果",
    "AUTHOR_CONCLUSION": "作者结论",
    "BACKGROUND": "研究背景",
}


def _humanize_answer(answer: str, language: str) -> str:
    """Prevent model prose from leaking internal schema vocabulary to end users."""
    if language != "zh":
        return answer
    answer = re.sub(
        r"\*\*总结词[：:]\s*([^*]+)\*\*",
        lambda match: f"**{match.group(1).strip()}**",
        answer,
    )
    answer = re.sub(r"\*\*总结词[：:]\*\*\s*", "", answer)
    for internal, label in sorted(ZH_INTERNAL_TERMS.items(), key=lambda item: -len(item[0])):
        answer = answer.replace(internal, label)
    answer = re.sub(r"\brun_id\s*[:：]", "数据版本：", answer, flags=re.IGNORECASE)
    answer = re.sub(r"\breview_status\s*[:：]", "审核状态：", answer, flags=re.IGNORECASE)
    normal_phrases = (
        "在已检测的正常数据中未检出该融合，但这不能证明肿瘤特异性。",
        "在已检测的正常数据中未检出该融合",
        "在已测试正常数据中未检出该融合",
        "在当前纳入的正常组织数据中未检出该融合",
    )
    for phrase in normal_phrases:
        answer = answer.replace(phrase, "在本数据库收集的正常数据中未检测出该融合")
    return answer


class HermesPlanner:
    """Model adapter that exposes bounded actions, not unrestricted code."""

    def __init__(self, registry: SkillRegistry, client: Any | None = None):
        self.registry = registry
        self.client = client or OllamaClient(
            timeout=float(os.getenv("HERMES_MODEL_TIMEOUT", "60")),
            retries=int(os.getenv("HERMES_MODEL_RETRIES", "0")),
        )

    def schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["execute", "revise", "final", "clarify", "degrade"]},
                "skill": {"type": ["string", "null"], "enum": [*self.registry.names(), None]},
                "arguments": {"type": "object"},
                "purpose": {"type": "string", "maxLength": 240},
                "answer": {"type": "string", "maxLength": 12000},
            },
            "required": ["action", "skill", "arguments", "purpose", "answer"],
            "additionalProperties": False,
        }

    def _catalog(self, question: str) -> list[dict[str, Any]]:
        """Expose a relevant Skill subset so small local models keep context."""
        lower = question.lower()
        selected = {
            "search-fusions", "gene-pair-details", "evidence-summary", "research-brief",
            "literature-evidence", "literature-claim-search", "literature-understanding", "literature-research-brief",
            "literature-gene-pairs", "atlas-overview", "latest-literature-fusion-event", "semantic-query",
            "semantic-aggregate", "semantic-plan", "graph-neighborhood", "methodology",
        }
        if os.getenv("RAG_ENABLED", "false").lower() in {"1", "true", "yes", "on"}:
            selected.add("fusion-rag-search")
        routes = {
            "癌": {"cancer-context", "cancer-landscape"}, "cancer": {"cancer-context", "cancer-landscape"},
            "细胞": {"cell-line-profile", "compare-cell-lines", "cell-line-isoform-ranking"},
            "cell line": {"cell-line-profile", "compare-cell-lines", "cell-line-isoform-ranking"},
            "isoform": {"isoform-details", "compare-isoforms", "rank-isoforms"},
            "异构": {"isoform-details", "compare-isoforms", "rank-isoforms"},
            "伙伴": {"gene-partners"}, "partner": {"gene-partners"},
            "剪接": {"splice-landscape"}, "splice": {"splice-landscape"},
            "breakpoint": {"breakpoint-details"}, "断点": {"breakpoint-details"},
            "正常": {"normal-evidence"}, "normal": {"normal-evidence"},
            "排名": {"rank-entities", "rank-isoforms"}, "rank": {"rank-entities", "rank-isoforms"},
            "统计": {"semantic-plan"}, "数量": {"semantic-plan"}, "样本数": {"semantic-plan"},
            "重复": {"semantic-plan"}, "reproduc": {"semantic-plan"}, "count": {"semantic-plan"},
            "覆盖": {"annotation-coverage"}, "coverage": {"annotation-coverage"},
        }
        for token, names in routes.items():
            if token in lower:
                selected.update(names)
        catalog = []
        for name in self.registry.names():
            if name not in selected:
                continue
            registered = self.registry.get(name)
            catalog.append({
                "name": name,
                "description": registered.definition.metadata["description"],
                "parameters": registered.definition.metadata["parameters"],
                # Small, reviewed demonstrations help the planner map an ordinary
                # scientific question to a constrained argument object.  The
                # entrypoint instructions stay outside the model context so a
                # Skill cannot turn into a prompt-injection channel.
                "examples": registered.definition.metadata["examples"][:3],
                "evidence_boundaries": registered.definition.metadata["evidence_boundaries"],
            })
        return catalog

    @staticmethod
    def _context_observations(observations: list[dict[str, Any]], limit: int = 26000) -> list[dict[str, Any]]:
        kept: list[dict[str, Any]] = []
        size = 0
        for item in reversed(observations):
            encoded = json.dumps(item, ensure_ascii=False, default=str)
            remaining = limit - size
            if remaining <= 0:
                break
            if len(encoded) > remaining:
                kept.append({"skill": item.get("skill"), "result": encoded[:remaining], "truncated_for_context": True})
                break
            kept.append(item)
            size += len(encoded)
        return list(reversed(kept))

    def next_action(self, question: str, language: str, history: list[dict[str, str]], observations: list[dict[str, Any]], calls_remaining: int) -> RuntimeAction:
        catalog = self._catalog(question)
        contract = evidence_contract([
            {"data": item.get("result")} for item in observations if isinstance(item, dict) and "result" in item
        ])
        messages: list[dict[str, str]] = [{"role": "system", "content": RUNTIME_SYSTEM}]
        for item in history[-6:]:
            if item.get("role") in {"user", "assistant"}:
                messages.append({"role": item["role"], "content": str(item.get("content", ""))[:2500]})
        messages.append({"role": "user", "content": json.dumps({
            "language": language, "question": question,
            "calls_remaining": calls_remaining, "skill_catalog": catalog,
            "observations": self._context_observations(filter_observations_for_synthesis(observations)),
            "neurosymbolic_evidence_contract": contract,
            "instruction": "Choose the next action. Final answers must cite returned DOI/PMID identifiers where available and state evidence limitations.",
        }, ensure_ascii=False)})
        data = json.loads(self.client.chat(messages, self.schema()))
        if not isinstance(data, dict):
            raise ValueError("Planner returned a non-object")
        action, skill, arguments = str(data.get("action", "")), data.get("skill"), data.get("arguments")
        if action not in {"execute", "revise", "final", "clarify", "degrade"} or not isinstance(arguments, dict):
            raise ValueError("Planner returned an invalid action")
        if action in {"execute", "revise"}:
            if not isinstance(skill, str):
                raise ValueError("Execute/revise action requires a Skill")
            self.registry.get(skill)
        else:
            skill = None
        return RuntimeAction(action, skill, arguments, str(data.get("purpose", "")), str(data.get("answer", "")).strip())

    @staticmethod
    def _synthesis_observations(observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Keep the graph-RAG evidence visible while bounding the final model context."""
        quotas = {
            "research-brief": 8000,
            "fusion-rag-search": 24000,
            "literature-understanding": 14000,
            "literature-claim-search": 10000,
            "graph-neighborhood": 6000,
        }
        selected = []
        for item in observations:
            skill = str(item.get("skill", ""))
            if "result" not in item:
                continue
            encoded = json.dumps(item, ensure_ascii=False, default=str)
            limit = quotas.get(skill, 5000)
            if len(encoded) > limit:
                selected.append({"skill": skill, "result": encoded[:limit], "truncated_for_synthesis": True})
            else:
                selected.append(item)
        return selected

    def final_synthesis(self, question: str, language: str, history: list[dict[str, str]], observations: list[dict[str, Any]]) -> RuntimeAction:
        schema = {
            "type": "object",
            "properties": {"answer": {"type": "string", "maxLength": 16000}},
            "required": ["answer"],
            "additionalProperties": False,
        }
        messages: list[dict[str, str]] = [{"role": "system", "content": SYNTHESIS_SYSTEM}]
        for item in history[-4:]:
            if item.get("role") in {"user", "assistant"}:
                messages.append({"role": item["role"], "content": str(item.get("content", ""))[:2000]})
        contract = evidence_contract([
            {"data": item.get("result")} for item in observations if isinstance(item, dict) and "result" in item
        ])
        messages.append({"role": "user", "content": json.dumps({
            "language": language,
            "question": question,
            "observations": self._synthesis_observations(filter_observations_for_synthesis(observations)),
            "neurosymbolic_evidence_contract": contract,
            "instruction": "Synthesize the final evidence-grounded answer. Do not call more tools.",
        }, ensure_ascii=False)})
        data = json.loads(self.client.chat(messages, schema))
        answer = str(data.get("answer", "")).strip() if isinstance(data, dict) else ""
        if not answer:
            raise ValueError("Synthesis model returned an empty answer")
        return RuntimeAction("final", answer=answer, purpose="Synthesize retrieved graph and literature evidence.")


def _bounded_observation(skill: str, output: dict[str, Any], max_chars: int) -> dict[str, Any]:
    encoded = json.dumps(output, ensure_ascii=False, default=str)
    return {"skill": skill, "result": output if len(encoded) <= max_chars else encoded[:max_chars], "truncated": len(encoded) > max_chars}


def _control_state_summary(skill: str, output: dict[str, Any]) -> dict[str, Any]:
    """Keep a fixed, non-sensitive state record independent of the chat window."""
    meta = output.get("meta", {}) if isinstance(output, dict) else {}
    data = output.get("data") if isinstance(output, dict) else None
    if isinstance(data, dict) and isinstance(data.get("steps"), list):
        row_count = sum(len(item.get("rows", [])) for item in data["steps"] if isinstance(item, dict) and isinstance(item.get("rows"), list))
        result_kind, step_count = "steps", len(data["steps"])
    elif isinstance(data, list):
        row_count, result_kind, step_count = len(data), "list", None
    elif isinstance(data, dict):
        row_count, result_kind, step_count = (0 if not data else 1), "dict", None
    else:
        row_count, result_kind, step_count = None, type(data).__name__, None
    return {"skill": skill, "source_family": str(meta.get("workflow") or meta.get("execution") or "reviewed_skill"), "data_release": meta.get("data_release"), "result_kind": result_kind, "step_count": step_count, "row_count": row_count, "empty": row_count == 0}


def _user_negates_prior_answer(message: str, history: list[dict[str, str]]) -> bool:
    if not any(item.get("role") == "assistant" for item in history):
        return False
    return any(token in message.lower() for token in ("不对", "答错", "错误", "重新检查", "不是这样", "不准确", "wrong", "incorrect", "that is not", "check again"))


def _explicit_boolean_claims(output: dict[str, Any]) -> set[tuple[str, bool]]:
    """Find only explicit structured pair-level flags, never prose inferences."""
    claims: set[tuple[str, bool]] = set()
    def visit(value: Any) -> None:
        if isinstance(value, dict):
            pair = value.get("gene_pair_id")
            for key in ("is_collected", "reported"):
                if isinstance(pair, str) and isinstance(value.get(key), bool):
                    claims.add((f"{key}:{pair}", value[key]))
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)
    visit(output.get("data") if isinstance(output, dict) else None)
    return claims


def _fallback_summary(observations: list[dict[str, Any]], language: str) -> str:
    names = [item["skill"] for item in observations if "result" in item]
    failed_skills = [str(item.get("skill")) for item in observations if item.get("error") and item.get("skill")]
    if language == "zh":
        if names:
            return (f"已完成受控检索（{'、'.join(names)}），但语言模型未能完成可靠的规划或综合；"
                    "因此未生成完整语义回答。请在模型服务恢复后重试。")
        if failed_skills:
            return (f"本次受控检索未能从 { '、'.join(dict.fromkeys(failed_skills)) } 返回可用数据；"
                    "这不表示语言模型服务不可用，也不能据此推断该融合或其文献证据不存在。")
        return "语言模型未能完成查询规划，且没有任何成功的数据检索结果；未生成语义回答。请在模型服务恢复后重试。"
    if names:
        return (f"Controlled retrieval completed ({', '.join(names)}), but the language model could not reliably plan or synthesize; "
                "no complete semantic answer was generated. Retry after the model service recovers.")
    if failed_skills:
        return (f"Controlled retrieval returned no usable data from {', '.join(dict.fromkeys(failed_skills))}. "
                "This does not imply that the language model is unavailable or that the fusion/evidence is absent.")
    return "The language model could not complete query planning and no data retrieval succeeded; no semantic answer was generated. Retry after the model service recovers."


def _render_fusion_search(output: dict[str, Any], language: str) -> str:
    """Render bounded fusion-search results without a synthesis model call."""
    rows = output.get("data") if isinstance(output, dict) else []
    rows = rows if isinstance(rows, list) else []
    if not rows:
        if language == "zh":
            return "当前核心数据库中未检出与该方向性基因对完全匹配的记录。此结果仅说明当前发布版本未收录，不等同于该融合在所有研究或样本中不存在。"
        return "No exact direction-preserving gene-pair record was found in the current core release. This means it is not collected in this release, not that it is absent from all studies or samples."
    names = [str(row.get("fusion_name") or row.get("gene_pair_id") or "未知") for row in rows[:5] if isinstance(row, dict)]
    if language == "zh":
        return "当前核心数据库检出匹配记录：" + "、".join(names) + "。"
    return "Matching records in the current core release: " + ", ".join(names) + "."


def _render_literature_corpus_metrics(output: dict[str, Any], language: str) -> str:
    data = output.get("data", {}) if isinstance(output, dict) else {}
    data = data if isinstance(data, dict) else {}
    scope = data.get("publication_date_scope", {})
    scope = scope if isinstance(scope, dict) else {}
    start, end = scope.get("date_from"), scope.get("date_to")
    if language == "zh":
        span = f"{start} 至 {end}" if start and end else "当前已导入的全部时间范围"
        return "\n".join([
            "## 文献语料库统计",
            f"- **去重论文数：** {data.get('unique_paper_count', 0)} 篇。",
            f"- **统计范围：** {span}；按发表日期（含起止日期）统计。",
            f"- **相关记录数：** {data.get('relevant_record_count', 0)} 条。",
            "", "---", "", "## 统计口径",
            "- **去重规则：** 有 DOI 时按规范化 DOI 去重；缺失 DOI 时按 PMID 去重。",
            "- **证据边界：** “相关”表示自动筛选保留，不等同于人工审核、独立实验数或机制证据。",
        ])
    span = f"{start} through {end}" if start and end else "the full imported corpus"
    return f"## Literature corpus metrics\n- **Deduplicated papers:** {data.get('unique_paper_count', 0)}.\n- **Scope:** {span}, inclusive by publication date.\n- **Relevant source records:** {data.get('relevant_record_count', 0)}."


def _evidence_fallback(seed: Any, outputs: dict[str, dict[str, Any]], records: list[Any], observations: list[dict[str, Any]], language: str) -> str:
    """Prefer the reviewed deterministic research formatter when possible."""
    if seed is not None and getattr(seed, "output", "") == "deterministic_literature_corpus_metrics_summary":
        return _render_literature_corpus_metrics(outputs.get("literature-corpus-metrics", {}), language)
    if seed is not None and getattr(seed, "output", "") in {
        "deterministic_atlas_latest_summary", "deterministic_semantic_query_summary",
    }:
        semantic_data = outputs.get("semantic-query", {}).get("data", {})
        overview = semantic_data.get("atlas_counts", {}) if isinstance(semantic_data, dict) else outputs.get("atlas-overview", {}).get("data", {})
        latest = semantic_data.get("latest_literature_fusion_event", {}) if isinstance(semantic_data, dict) else outputs.get("latest-literature-fusion-event", {}).get("data", {})
        breast = semantic_data.get("literature_breast_cancer_fusion_events", {}) if isinstance(semantic_data, dict) else {}
        counts = overview.get("counts", {}) if isinstance(overview, dict) else {}
        article = latest.get("article", {}) if isinstance(latest, dict) else {}
        event = latest.get("fusion_event", {}) if isinstance(latest, dict) else {}
        collection = latest.get("atlas_collection", {}) if isinstance(latest, dict) else {}
        if language == "zh":
            lines = ["## 数据库规模"]
            if counts:
                lines.extend([
                    f"- **基因对：** 当前数据库收录 {counts.get('gene_pair', '未知')} 个。",
                    f"- **转录本异构体：** 当前数据库收录 {counts.get('isoform', '未知')} 个。",
                ])
            else:
                lines.append("- **数据库总量：** 本次未能读取当前数据库统计。")
            if "latest_literature_fusion_event" in semantic_data:
                lines.extend(["", "---", "", "## 最新文献中的明确融合事件"])
            if "latest_literature_fusion_event" in semantic_data and event and article:
                identifier = "；".join(part for part in (
                    f"PMID {article.get('pmid')}" if article.get("pmid") else "",
                    f"DOI {article.get('doi')}" if article.get("doi") else "",
                ) if part)
                lines.extend([
                    f"- **融合事件：** {event.get('fusion_name', '未知')}。",
                    f"- **文献：** {article.get('title') or '未提供题名'}{f'（{identifier}）' if identifier else ''}。",
                    f"- **发表日期：** {article.get('normalized_publication_date') or article.get('publication_date') or '未提供'}。",
                    "- **数据库收录：** " + (
                        f"已收录为 {collection.get('fusion_name') or event.get('fusion_name')}。"
                        if collection.get("is_collected") else "当前核心数据库未收录该方向性基因对。"
                    ),
                ])
            elif "latest_literature_fusion_event" in semantic_data:
                lines.append("- **最新事件：** 本次未能从每日文献索引读取含明确融合基因对的记录。")
            if "literature_breast_cancer_fusion_events" in semantic_data:
                lines.extend(["", "---", "", "## 乳腺癌相关文献中的明确融合事件"])
                events = breast.get("fusion_events", []) if isinstance(breast, dict) else []
                if events:
                    total_events = breast.get("fusion_event_count", len(events))
                    shown_events = events[:20]
                    lines.append(f"- **检出融合基因对：** 共 {total_events} 个（以下列出前 {len(shown_events)} 个，按匹配文献数和最新日期排序）。")
                    for item in shown_events:
                        status = "已收录" if item.get("atlas_collection", {}).get("is_collected") else "当前核心数据库未收录"
                        lines.append(
                            f"- **{item.get('fusion_name', '未知')}：** 出现在 {item.get('article_count', 0)} 篇匹配文献中；"
                            f"最新发表日期 {item.get('latest_publication_date', '未知')}；{status}。"
                        )
                else:
                    lines.append("- 当前导入文献中未检出同时包含乳腺癌关键词和明确融合基因对写法的记录。")
            lines.extend(["", "---", "", "## 说明", "- **检索口径：** 最新记录按 PubMed 发表日期标准化后排序；融合事件来自题名或摘要中的明确基因对写法。"])
            return "\n".join(lines)
        lines = ["## Database scope"]
        if counts:
            lines.extend([
                f"- **Gene pairs:** {counts.get('gene_pair', 'unknown')}",
                f"- **Isoforms:** {counts.get('isoform', 'unknown')}",
            ])
        lines.extend(["", "---", "", "## Newest explicit fusion event in daily literature"])
        if event and article:
            lines.extend([
                f"- **Fusion event:** {event.get('fusion_name', 'unknown')}",
                f"- **Article:** {article.get('title') or 'Untitled'}",
                f"- **Publication date:** {article.get('normalized_publication_date') or article.get('publication_date') or 'unknown'}",
                "- **Atlas collection:** " + ("Collected." if collection.get("is_collected") else "Not represented in the current core atlas."),
            ])
        return "\n".join(lines)
    if seed is not None and getattr(seed, "output", "") == "deterministic_fusion_search_summary":
        return _render_fusion_search(outputs.get("search-fusions", {}), language)
    return _fallback_summary(observations, language)


_SEMANTIC_METRIC_LABELS_ZH = {
    "distinct_entities": "实体数",
    "supporting_sample_count": "支持样本数",
    "supporting_cell_line_count": "支持细胞系数",
    "cross_sample_reproducibility": "跨样本重复观察数",
    "total_supporting_reads": "支持 reads 总数",
    "mean_reconstructed_ffpm": "平均重建 FFPM",
}


def _semantic_plan_validation_error(output: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return one reviewed catalog error from a Skill observation, if present."""
    if not isinstance(output, dict):
        return None
    data = output.get("data")
    error = data.get("validation_error") if isinstance(data, dict) else None
    return error if isinstance(error, dict) else None


def _semantic_plan_execution_error(output: dict[str, Any] | None) -> dict[str, Any] | None:
    """Read an operational semantic-plan failure without treating it as repairable.

    Query timeouts and unavailable local services do not say anything about
    the user's requested observation.  Keeping them separate from catalog
    validation errors prevents an LLM from attempting a meaningless repair or
    fabricating a prose answer after an empty observation.
    """
    if not isinstance(output, dict):
        return None
    data = output.get("data")
    error = data.get("execution_error") if isinstance(data, dict) else None
    return error if isinstance(error, dict) else None


def _semantic_plan_resource_message(error: dict[str, Any], language: str) -> str:
    code = str(error.get("code") or "DATA_API_UNAVAILABLE")
    if language == "zh":
        return (
            f"受控统计查询暂时不可用（{code}），未返回可用于回答的问题数据。"
            "系统没有据此推断‘无记录’或生成统计结论；请稍后重试。"
        )
    return (
        f"The controlled statistical query is temporarily unavailable ({code}) and returned no data. "
        "The system did not infer absence or generate a statistical conclusion; please retry later."
    )


def _validation_clarification(error: dict[str, Any], language: str) -> str:
    """Turn a second failed constrained repair into one actionable question.

    A catalog failure is not evidence that the requested observation is absent.
    The bounded repair policy therefore stops after one model repair and asks
    for the missing scientific scope instead of repeatedly sampling a model.
    """
    field = str(error.get("field") or "query field")
    allowed = error.get("allowed_values")
    choices = "、".join(str(value) for value in allowed[:8]) if isinstance(allowed, list) else ""
    code = str(error.get("code") or "VALIDATION_ERROR")
    if language == "zh":
        labels = {
            "entity_level": "统计实体层级（基因对、断点或异构体）",
            "metrics": "统计指标",
            "group_by": "分组维度",
            "filters": "筛选范围",
            "per_group_limit": "每组排名范围",
            "data_release": "数据版本范围",
        }
        target = labels.get(field, "查询口径")
        suffix = f" 可选范围：{choices}。" if choices else ""
        return f"该统计计划两次未能通过受控目录校验（{code}）。请明确{target}，我再执行查询。{suffix}"
    suffix = f" Allowed values: {choices}." if choices else ""
    return f"The statistical plan failed the reviewed catalog validation twice ({code}). Please clarify the {field} before I run it again.{suffix}"


def _runtime_family(tools_used: list[str], events: list[RuntimeEvent]) -> str:
    """Classify a turn for aggregate monitoring without persisting its text."""
    tools = set(tools_used)
    if "semantic-plan" in tools or any(event.skill == "semantic-plan" for event in events):
        return "atlas_semantic_statistics"
    if {"graph-neighborhood", "fusion-rag-search"} & tools:
        return "graph_or_rag_evidence"
    if any("literature" in tool for tool in tools):
        return "literature_retrieval"
    if any(event.kind == "clarification" for event in events):
        return "clarification"
    return "other_reviewed_skill"


def _semantic_plan_steps(output: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Read successful semantic-plan steps without trusting free-form output."""
    if not isinstance(output, dict):
        return []
    data = output.get("data")
    if not isinstance(data, dict):
        return []
    steps = data.get("steps")
    return [step for step in steps if isinstance(step, dict)] if isinstance(steps, list) else []


def _semantic_plan_answers_ranked_entity_question(question: str, output: dict[str, Any] | None) -> bool:
    """Avoid ending a 'top fusion per cancer' turn before the fusion identity exists.

    The model sometimes first requests a cancer-only aggregate, then repairs it
    after observing that no entity identifier was returned.  A successful first
    call is not sufficient for this specific question shape.
    """
    steps = _semantic_plan_steps(output)
    if not steps:
        return False
    lower = question.lower()
    asks_ranked_entity = (
        any(token in lower for token in ("最多", "最高", "top", "leading", "排名"))
        and any(token in lower for token in ("癌种", "cancer"))
        and any(token in lower for token in ("融合", "fusion", "基因对", "gene pair"))
    )
    if not asks_ranked_entity:
        return True
    return any(
        any(isinstance(row, dict) and row.get("entity_id") for row in step.get("rows", []))
        for step in steps
    )


def _render_semantic_plan(output: dict[str, Any], language: str) -> str:
    """Deterministically render validated aggregate results.

    This path deliberately does not ask the model to make one more tool
    decision after an audited result is already available.  It is intentionally
    limited to the returned dimensions and catalog metrics.
    """
    steps = _semantic_plan_steps(output)
    meta = output.get("meta", {}) if isinstance(output, dict) else {}
    release = meta.get("resolved_data_release") or meta.get("data_release", {}).get("run_id")
    entity_labels = {"gene_pair": "Fusion gene pair", "breakpoint": "Breakpoint", "isoform": "Isoform"}
    entity_labels_zh = {"gene_pair": "融合基因对", "breakpoint": "断点", "isoform": "异构体"}

    def compact_entity(value: Any) -> str:
        text = str(value or "")
        return text if len(text) <= 180 else f"{text[:128]}…{text[-40:]}"

    if language != "zh":
        lines = ["## Validated Atlas statistics"]
        if release:
            lines.append(f"- **Data release:** {release}.")
        for step in steps:
            rows = step.get("rows", [])
            lines.extend(["", f"### {step.get('id', 'Result')}"])
            if not rows:
                lines.append("- No represented observations matched the validated scope.")
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                scope = "; ".join(
                    f"{key}={value}" for key, value in row.items()
                    if key not in _SEMANTIC_METRIC_LABELS_ZH and key != "entity_id"
                )
                entity = compact_entity(row.get("entity_id", "")).replace("|", "--")
                entity_label = entity_labels.get(str(step.get("query_plan", {}).get("entity_level", "")), "Entity")
                metrics = "; ".join(
                    f"{key.replace('_', ' ')} {value}"
                    for key, value in row.items() if key in _SEMANTIC_METRIC_LABELS_ZH
                )
                rendered_entity = f"{entity_label} {entity}" if entity else ""
                lines.append(f"- **{scope or entity or 'Result'}:** " +
                             "; ".join(part for part in (rendered_entity, metrics) if part) + ".")
        lines.extend(["", "---", "", "**Interpretation boundary:** Cross-sample reproducibility is a count-based repeat-observation signal, not biological reproducibility or population prevalence."])
        return "\n".join(lines)

    lines = ["## 受控统计结果"]
    if release:
        lines.append(f"- **数据版本：** {release}。")
    for step in steps:
        rows = step.get("rows", [])
        plan = step.get("query_plan", {}) if isinstance(step.get("query_plan"), dict) else {}
        group_by = plan.get("group_by", [])
        group_text = "、".join(str(item) for item in group_by) if isinstance(group_by, list) else ""
        lines.extend(["", f"### {step.get('id', '统计结果')}"])
        if group_text:
            lines.append(f"- **分组口径：** 按 {group_text} 汇总。")
        if not rows:
            lines.append("- **结果：** 在已验证的筛选范围内没有匹配的已收录观察。")
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            entity = compact_entity(row.get("entity_id", "")).replace("|", "--")
            entity_label = entity_labels_zh.get(str(plan.get("entity_level", "")), "实体")
            scope_values = [
                f"{key} {value}" for key, value in row.items()
                if key not in _SEMANTIC_METRIC_LABELS_ZH and key != "entity_id"
            ]
            label = "；".join(scope_values) or entity or "结果"
            details = []
            if entity:
                details.append(f"{entity_label} {entity}")
            for key, value in row.items():
                if key in _SEMANTIC_METRIC_LABELS_ZH:
                    details.append(f"{_SEMANTIC_METRIC_LABELS_ZH[key]} {value}")
            lines.append(f"- **{label}：** " + "；".join(details) + "。")
    lines.extend([
        "", "---", "", "## 证据边界",
        "- **重复观察口径：** 跨样本重复观察数是不同样本标识的计数信号，不是生物学可重复性、患病率或因果效应估计。",
        "- **数据范围：** 上述结果仅描述当前数据版本中已收录的观察。",
    ])
    return "\n".join(lines)


def _build_evidence_package(
    outputs: list[dict[str, Any]], events: list[RuntimeEvent], citations: list[dict[str, str]],
) -> dict[str, Any]:
    """Return a compact, user-visible provenance bundle for cross-source answers."""
    sources = []
    for output in outputs:
        meta = output.get("meta", {}) if isinstance(output, dict) else {}
        data = output.get("data", {}) if isinstance(output, dict) else {}
        sources.append({
            "data_source": meta.get("workflow") or meta.get("execution") or "reviewed_skill",
            "data_release": meta.get("data_release"),
            "has_result": isinstance(data, (dict, list)),
        })
    return {
        "version": "1.0",
        "sources": sources,
        "citation_count": len(citations),
        "cross_source": len({item["data_source"] for item in sources}) > 1,
        "failed_steps": [asdict(event) for event in events if event.status in {"failed", "unavailable", "deadline_exceeded"}],
    }


class HermesFusionAgent:
    """A small, production-bounded PC-FRIA research-agent prototype."""

    def __init__(self, registry: SkillRegistry, executor: SkillExecutor, planner: HermesPlanner):
        self.registry, self.executor, self.planner = registry, executor, planner
        self.bootstrap = ResearchPlanner(registry)
        self.max_calls = min(max(int(os.getenv("HERMES_MAX_TOOL_CALLS", "6")), 1), 8)
        # A general semantic turn may need one plan, one bounded correction
        # after inspecting the first result, and one final synthesis.  Keep
        # that final synthesis slot instead of reporting successful tools as a
        # model failure merely because both calls were spent on planning.
        self.max_model_calls = min(max(int(os.getenv("HERMES_MAX_MODEL_CALLS", "3")), 1), 4)
        # A planner may revise only after a machine-readable validation error.
        # The hard cap is deliberately three even if a deployment configures a
        # larger value; repeated self-correction is not evidence gathering.
        self.max_semantic_plan_repairs = min(max(int(os.getenv(
            "HERMES_MAX_SEMANTIC_PLAN_REPAIRS",
            os.getenv("HERMES_MAX_REFLECTION_ROUNDS", "1"),
        )), 0), 3)
        self.turn_timeout = min(max(float(os.getenv("HERMES_TURN_TIMEOUT", "240")), 30), 280)
        self.max_observation_chars = min(max(int(os.getenv("HERMES_MAX_OBSERVATION_CHARS", "24000")), 2000), 60000)

    @classmethod
    def from_default_configuration(cls, skills_root: str | Path) -> "HermesFusionAgent":
        registry = SkillRegistry(skills_root)
        return cls(registry, SkillExecutor(registry), HermesPlanner(registry))

    @classmethod
    def from_provider(cls, skills_root: str | Path, provider: str) -> "HermesFusionAgent":
        registry = SkillRegistry(skills_root)
        if provider == "ollama":
            client = OllamaClient(
                timeout=float(os.getenv("HERMES_MODEL_TIMEOUT", "60")),
                retries=int(os.getenv("HERMES_MODEL_RETRIES", "0")),
            )
        elif provider == "deepseek":
            client = DeepSeekClient(
                timeout=float(os.getenv("HERMES_DEEPSEEK_TIMEOUT", "180")),
                retries=int(os.getenv("DEEPSEEK_RETRIES", "0")),
            )
        else:
            raise ValueError("Unsupported Hermes model provider")
        return cls(registry, SkillExecutor(registry), HermesPlanner(registry, client))

    @staticmethod
    def _resolve_follow_up(message: str, history: list[dict[str, str]]) -> str:
        if FUSION.search(message):
            return message
        for item in reversed(history):
            match = FUSION.search(str(item.get("content", "")))
            if match:
                return f"{match.group(1)}-{match.group(2)}：{message}"
        return message

    @staticmethod
    def _bind_execution_context(
        skill: str | None, arguments: dict[str, Any], question: str, *, replanned: bool = False,
        run_source: str = "production", evaluation_run_id: str | None = None,
    ) -> dict[str, Any]:
        """Attach non-user-visible audit context without expanding Skill authority."""
        if skill != "semantic-plan":
            return arguments
        raw_plan = arguments.get("plan_json")
        if not isinstance(raw_plan, str):
            return arguments
        try:
            plan = json.loads(raw_plan)
        except json.JSONDecodeError:
            return arguments
        if not isinstance(plan, dict):
            return arguments
        # Keep the plan's measurement scope faithful to the question.  The
        # planner sometimes adds a reproducibility metric as a helpful extra,
        # but that changes the requested statistic and makes audit comparison
        # needlessly unstable.  It remains available when explicitly asked.
        asks_cross_sample = any(token in question.lower() for token in (
            "跨样本", "重复观察", "可重复", "重复性", "reproduc", "repeat", "cross-sample",
        ))
        asks_support_samples = any(token in question.lower() for token in (
            "支持样本", "样本数", "supporting sample", "sample count",
        ))
        for step in plan.get("steps", []):
            if not isinstance(step, dict):
                continue
            metrics = step.get("metrics")
            if not isinstance(metrics, list):
                continue
            pruned = list(metrics)
            if not asks_cross_sample:
                pruned = [metric for metric in pruned if metric != "cross_sample_reproducibility"]
            if asks_cross_sample and not asks_support_samples:
                pruned = [metric for metric in pruned if metric != "supporting_sample_count"]
            if pruned:
                step["metrics"] = pruned
        # Do not trust a model-supplied correlation value.  The Data API logs
        # only this irreversible digest, never the raw question.
        plan["question_hash"] = hashlib.sha256(question.encode("utf-8")).hexdigest()
        plan["replanned"] = replanned
        plan["run_source"] = run_source
        if run_source == "evaluation" and evaluation_run_id:
            plan["evaluation_run_id"] = evaluation_run_id
        return {**arguments, "plan_json": json.dumps(plan, ensure_ascii=False, separators=(",", ":"))}

    @staticmethod
    def _normalize_arguments(arguments: dict[str, Any]) -> dict[str, Any]:
        normalized = dict(arguments)
        value = normalized.get("gene_pair_id")
        if isinstance(value, str):
            match = FUSION.fullmatch(value.strip())
            if match:
                left = LEGACY_GENE_ALIASES.get(match.group(1).upper(), match.group(1).upper())
                normalized["gene_pair_id"] = f"{left}|{match.group(2).upper()}"
        return normalized

    @staticmethod
    def _write_runtime_audit(
        question: str, turn: HermesTurn, started: float, *, model_calls: int,
        run_source: str = "production", evaluation_run_id: str | None = None,
        control_loop: dict[str, Any] | None = None,
    ) -> None:
        """Persist operational signals, never question/answer/result content."""
        validation_errors = [
            event.error_code for event in turn.events
            if event.status == "validation_failed" and event.error_code
        ]
        try:
            write_runtime_audit_event({
                "request_id": turn.request_id,
                "run_source": run_source,
                "evaluation_run_id": evaluation_run_id if run_source == "evaluation" else None,
                "question_hash": hashlib.sha256(question.encode("utf-8")).hexdigest(),
                "route_family": _runtime_family(turn.tools_used, turn.events),
                "status": turn.status,
                "tools_used": sorted(set(turn.tools_used)),
                "event_statuses": [event.status for event in turn.events],
                "validation_error_codes": validation_errors,
                "replan_attempted": bool(validation_errors),
                "clarification_returned": any(event.kind == "clarification" for event in turn.events),
                "model_call_count": model_calls,
                "duration_ms": round((time.monotonic() - started) * 1000, 2),
                "data_releases": turn.data_releases,
                # The value originates from the canonical Data API Skill output;
                # audit stores only aggregate metrics, never paper rows or question text.
                "literature_corpus_metrics": turn.evidence_package.get("literature_corpus_metrics", {}),
                "control_loop": control_loop or {},
            })
        except OSError:
            # User-facing science queries remain available if an operator has
            # made the audit destination temporarily unwritable.  The API plan
            # audit independently captures semantic-plan validation/execution.
            pass

    def _final_model_action(self, question: str, language: str, history: list[dict[str, str]], observations: list[dict[str, Any]]) -> RuntimeAction:
        synthesizer = getattr(self.planner, "final_synthesis", None)
        if callable(synthesizer) and hasattr(self.planner, "client"):
            return synthesizer(question, language, history, observations)
        return self.planner.next_action(question, language, history, observations, 0)

    def handle(
        self, message: str, language: str, history: list[dict[str, str]] | None = None,
        request_id: str | None = None, run_source: str = "test",
        evaluation_run_id: str | None = None,
    ) -> HermesTurn:
        # The HTTP application always supplies an explicit production/evaluation
        # source. Direct calls are predominantly unit tests, so isolate them
        # instead of contaminating production observations.
        if run_source not in {"production", "evaluation", "test"}:
            run_source = "test"
        request_id, history = request_id or str(uuid.uuid4()), history or []
        question = self._resolve_follow_up(message.strip(), history)
        turn_started = time.monotonic()
        refusal = refusal_for_question(question, language)
        if refusal:
            turn = HermesTurn(
                refusal, request_id, [], [],
                [RuntimeEvent(0, "refusal", "completed")], "refused",
            )
            self._write_runtime_audit(question, turn, turn_started, model_calls=0,
                                      run_source=run_source, evaluation_run_id=evaluation_run_id)
            return turn
        clarification = clarification_for_question(question, language)
        if clarification:
            turn = HermesTurn(
                clarification, request_id, [], [],
                [RuntimeEvent(0, "clarification", "completed")], "clarification_required",
            )
            self._write_runtime_audit(question, turn, turn_started, model_calls=0,
                                      run_source=run_source, evaluation_run_id=evaluation_run_id)
            return turn

        events: list[RuntimeEvent] = []
        observations: list[dict[str, Any]] = []
        raw_outputs: list[dict[str, Any]] = []
        outputs_by_skill: dict[str, dict[str, Any]] = {}
        execution_records: list[Any] = []
        tools_used: list[str] = []
        signatures: set[str] = set()
        seed = self.bootstrap.plan(question)
        queued = list(seed.steps) if seed else []
        final_answer = ""
        step = 0
        model_calls = 0
        control_loop: dict[str, Any] = {
            "actions": ["execute", "revise", "clarify", "degrade", "final"],
            "max_tool_steps": self.max_calls,
            "max_repair_rounds": self.max_semantic_plan_repairs,
            "transitions": [],
            "completed_steps": [],
            "l2_signals": [],
        }
        if seed is not None and any(item.skill == "fusion-rag-search" for item in seed.steps):
            control_loop["neurosymbolic_query_plan"] = {
                "plan_kind": "bounded_cross_source_evidence",
                "allowed_step_sources": ["atlas", "graph_rag"],
                "steps": [{"skill": item.skill, "purpose": item.purpose} for item in seed.steps],
                "model_may_generate_sql_or_cypher": False,
            }
        if _user_negates_prior_answer(message, history):
            control_loop["trigger_level"] = "L2_user_negation"
            control_loop["l2_signals"].append("USER_NEGATION")
            observations.append({"control_state": {"trigger": "USER_NEGATION", "instruction": "Re-check reviewed evidence; clarify or degrade if the prior scope cannot be recovered."}})
        while step < self.max_calls:
            step += 1
            if time.monotonic() - turn_started >= self.turn_timeout:
                final_answer = _evidence_fallback(seed, outputs_by_skill, execution_records, observations, language)
                events.append(RuntimeEvent(step, "runtime", "deadline_exceeded", error_code="TURN_TIMEOUT"))
                break
            # A validated semantic plan is already a complete, auditable data
            # result.  Do not spend a third model call asking it to choose the
            # same Skill again.  For ranked entity questions, wait until the
            # returned rows actually include the entity identity: the first
            # aggregate can be only a cancer-level coverage table and a model
            # may legitimately repair that plan once.
            semantic_output = outputs_by_skill.get("semantic-plan")
            execution_errors = [
                _semantic_plan_execution_error(item.get("result"))
                for item in observations
                if isinstance(item, dict)
            ]
            execution_errors = [error for error in execution_errors if error is not None]
            if execution_errors:
                final_answer = _semantic_plan_resource_message(execution_errors[-1], language)
                control_loop["trigger_level"] = "L1_execution_error"
                events.append(RuntimeEvent(
                    step, "semantic-plan", "resource_unavailable",
                    purpose="Stop after a controlled semantic-plan operational failure.",
                    error_code=str(execution_errors[-1].get("code") or "DATA_API_UNAVAILABLE"),
                ))
                break
            validation_errors = [
                _semantic_plan_validation_error(item.get("result"))
                for item in observations
                if isinstance(item, dict)
            ]
            validation_errors = [error for error in validation_errors if error is not None]
            if len(validation_errors) > self.max_semantic_plan_repairs:
                final_answer = _validation_clarification(validation_errors[-1], language)
                control_loop["trigger_level"] = "L1_validation_cap"
                events.append(RuntimeEvent(
                    step, "clarification", "completed",
                    purpose="A bounded semantic-plan repair failed; request the missing scientific scope.",
                    error_code=str(validation_errors[-1].get("code") or "VALIDATION_ERROR"),
                ))
                break
            if validation_errors:
                control_loop["trigger_level"] = "L1_catalog_repair"
                events.append(RuntimeEvent(
                    step, "reflection", "completed",
                    purpose="Revise only the invalid catalog field from the returned machine-readable error.",
                    error_code=str(validation_errors[-1].get("code") or "VALIDATION_ERROR"),
                ))
            if (
                seed is not None
                and seed.output == "deterministic_semantic_plan_summary"
                and not queued
                and _semantic_plan_answers_ranked_entity_question(question, semantic_output)
            ):
                final_answer = _render_semantic_plan(semantic_output or {}, language)
                events.append(RuntimeEvent(
                    step, "final", "completed", purpose="Render validated semantic-plan result deterministically."
                ))
                break
            if queued:
                planned = queued.pop(0)
                action = RuntimeAction("execute", planned.skill, planned.arguments, planned.purpose)
            elif seed is not None:
                # Semantic-query operations return a reviewed, fully structured
                # answer payload. Do not ask a generative model to reinterpret
                # it: small models can discard a valid zero/non-zero result and
                # emit a generic "no results" template. Render successful
                # semantic payloads deterministically instead.
                if (seed.output in {
                    "deterministic_atlas_latest_summary",
                    "deterministic_semantic_query_summary",
                } and "semantic-query" in outputs_by_skill) or (
                    seed.output == "deterministic_literature_corpus_metrics_summary"
                    and "literature-corpus-metrics" in outputs_by_skill
                ) or (
                    seed.output == "deterministic_fusion_search_summary"
                    and "search-fusions" in outputs_by_skill
                ):
                    final_answer = _evidence_fallback(seed, outputs_by_skill, execution_records, observations, language)
                    events.append(RuntimeEvent(step, "final", "completed", purpose="Render deterministic semantic-query summary."))
                    break
                if model_calls >= self.max_model_calls:
                    final_answer = _evidence_fallback(seed, outputs_by_skill, execution_records, observations, language)
                    events.append(RuntimeEvent(step, "model", "limit_reached", error_code="MODEL_CALL_LIMIT"))
                    break
                try:
                    model_calls += 1
                    action = self._final_model_action(question, language, history, observations)
                except (OllamaUnavailable, json.JSONDecodeError, ValueError) as exc:
                    final_answer = _evidence_fallback(seed, outputs_by_skill, execution_records, observations, language)
                    events.append(RuntimeEvent(step, "model", "unavailable", error_code=type(exc).__name__))
                    break
            else:
                if model_calls >= self.max_model_calls:
                    final_answer = _evidence_fallback(seed, outputs_by_skill, execution_records, observations, language)
                    events.append(RuntimeEvent(step, "model", "limit_reached", error_code="MODEL_CALL_LIMIT"))
                    break
                try:
                    model_calls += 1
                    action = self.planner.next_action(question, language, history, observations, self.max_calls - len(tools_used))
                except (OllamaUnavailable, json.JSONDecodeError, ValueError):
                    final_answer = _evidence_fallback(seed, outputs_by_skill, execution_records, observations, language)
                    events.append(RuntimeEvent(step, "model", "unavailable"))
                    break
            control_loop["transitions"].append({
                "round": step,
                "action": action.action,
                "skill": action.skill,
            })
            if action.action in {"final", "clarify", "degrade"}:
                final_answer = action.answer or _evidence_fallback(seed, outputs_by_skill, execution_records, observations, language)
                if action.action == "degrade":
                    control_loop["trigger_level"] = "L2_controlled_degrade"
                    events.append(RuntimeEvent(
                        step, "degrade", "completed", purpose=action.purpose,
                        error_code="CONTROLLED_DEGRADE",
                    ))
                else:
                    events.append(RuntimeEvent(step, action.action, "completed", purpose=action.purpose))
                break
            if action.action == "revise" and (not validation_errors or action.skill != "semantic-plan"):
                final_answer = _validation_clarification({
                    "code": "INVALID_REVISE_ACTION", "field": "action",
                }, language)
                control_loop["trigger_level"] = "L1_invalid_revise"
                events.append(RuntimeEvent(
                    step, "clarification", "completed", purpose="Reject an ungrounded plan revision.",
                    error_code="INVALID_REVISE_ACTION",
                ))
                break
            if action.action == "revise":
                action = RuntimeAction("execute", action.skill, action.arguments, action.purpose, action.answer)
            action = RuntimeAction(
                action.action, action.skill, self._normalize_arguments(action.arguments),
                action.purpose, action.answer,
            )
            replanned = any(
                isinstance(item.get("result"), dict)
                and isinstance(item["result"].get("data"), dict)
                and "validation_error" in item["result"]["data"]
                for item in observations
            )
            action = RuntimeAction(
                action.action, action.skill,
                self._bind_execution_context(
                    action.skill, action.arguments, question, replanned=replanned,
                    run_source=run_source, evaluation_run_id=evaluation_run_id,
                ),
                action.purpose, action.answer,
            )
            signature = json.dumps([action.skill, action.arguments], ensure_ascii=False, sort_keys=True)
            if signature in signatures:
                observations.append({"skill": action.skill, "error": "duplicate_call_rejected"})
                events.append(RuntimeEvent(step, "tool", "rejected", action.skill, action.purpose, error_code="DUPLICATE_CALL"))
                continue
            signatures.add(signature)
            started = time.monotonic()
            try:
                result = self.executor.execute(action.skill or "", action.arguments, f"{request_id}-hermes-{step}")
                elapsed = round((time.monotonic() - started) * 1000, 2)
                tools_used.append(action.skill or "")
                raw_outputs.append(result.output)
                outputs_by_skill[action.skill or ""] = result.output
                execution_records.append(result.record)
                observations.append(_bounded_observation(action.skill or "", result.output, self.max_observation_chars))
                if action.skill == "fusion-rag-search":
                    query_plan = control_loop.setdefault("neurosymbolic_query_plan", {
                        "plan_kind": "bounded_cross_source_evidence",
                        "allowed_step_sources": ["atlas", "graph_rag"],
                        "steps": [],
                        "model_may_generate_sql_or_cypher": False,
                    })
                    if not any(item.get("skill") == action.skill for item in query_plan["steps"]):
                        query_plan["steps"].append({"skill": action.skill, "purpose": action.purpose})
                control_loop["completed_steps"].append(_control_state_summary(action.skill or "", result.output))
                observations.append({"control_state": {"completed_steps": control_loop["completed_steps"][-8:]}})
                validation_error = (
                    _semantic_plan_validation_error(result.output)
                    if action.skill == "semantic-plan" else None
                )
                execution_error = (
                    _semantic_plan_execution_error(result.output)
                    if action.skill == "semantic-plan" else None
                )
                if execution_error:
                    events.append(RuntimeEvent(
                        step, "semantic-plan", "resource_unavailable", action.skill, action.purpose, elapsed,
                        str(execution_error.get("code") or "DATA_API_UNAVAILABLE"),
                    ))
                elif validation_error:
                    events.append(RuntimeEvent(
                        step, "semantic-plan", "validation_failed", action.skill, action.purpose, elapsed,
                        str(validation_error.get("code") or "VALIDATION_ERROR"),
                    ))
                else:
                    events.append(RuntimeEvent(step, "tool", "completed", action.skill, action.purpose, elapsed))
                    if action.skill == "semantic-plan":
                        rows = [
                            item.get("rows", []) for item in result.output.get("data", {}).get("steps", [])
                            if isinstance(item, dict)
                        ]
                        if rows and not any(rows):
                            control_loop["trigger_level"] = "L2_empty_result"
                            control_loop["l2_signals"].append("EMPTY_RESULT_OBSERVED")
                            events.append(RuntimeEvent(
                                step, "reflection", "completed",
                                purpose="A validated empty result is retained as an observed zero, not broadened by guesswork.",
                                error_code="EMPTY_RESULT_OBSERVED",
                            ))
                claims = _explicit_boolean_claims(result.output)
                prior_claims = {claim for item in raw_outputs[:-1] for claim in _explicit_boolean_claims(item)}
                conflicts = sorted({key for key, value in claims if (key, not value) in prior_claims})
                if conflicts:
                    control_loop["trigger_level"] = "L2_cross_source_conflict"
                    control_loop["l2_signals"].append("CROSS_SOURCE_CONFLICT")
                    control_loop["cross_source_conflicts"] = conflicts
                    observations.append({"control_state": {"trigger": "CROSS_SOURCE_CONFLICT", "conflicting_claim_keys": conflicts, "instruction": "Do not reconcile conflicting sources by guesswork; clarify or degrade with both provenances."}})
                    events.append(RuntimeEvent(step, "reflection", "completed", purpose="Structured sources disagreed on an explicit boolean claim.", error_code="CROSS_SOURCE_CONFLICT"))
            except SkillExecutionError as exc:
                elapsed = round((time.monotonic() - started) * 1000, 2)
                observations.append({"skill": action.skill, "error": exc.code})
                events.append(RuntimeEvent(step, "tool", "failed", action.skill, action.purpose, elapsed, exc.code))

        if not final_answer and model_calls < self.max_model_calls and time.monotonic() - turn_started < self.turn_timeout:
            try:
                model_calls += 1
                action = (self._final_model_action(question, language, history, observations)
                          if seed is not None else self.planner.next_action(question, language, history, observations, 0))
                final_answer = action.answer if action.action in {"final", "clarify"} else ""
            except (OllamaUnavailable, json.JSONDecodeError, ValueError):
                pass
        final_answer = final_answer or _evidence_fallback(seed, outputs_by_skill, execution_records, observations, language)
        final_answer = _humanize_answer(final_answer, language)
        neural_contract = evidence_contract(raw_outputs)
        final_answer = constrain_answer(final_answer, neural_contract, language)
        final_answer, grounding_verification = verify_answer_grounding(final_answer, raw_outputs, language)
        final_answer, citation_verification = verify_and_sanitize(final_answer, raw_outputs)
        if citation_verification["degraded"]:
            events.append(RuntimeEvent(
                step + 1, "citation_verification", "degraded",
                purpose="Removed unverified DOI/PMID identifiers without asking the model to repair them.",
                error_code=(
                    "CITATION_PAIR_MISMATCH" if citation_verification["mismatched_pair_count"]
                    else "CITATION_IDENTIFIER_UNVERIFIED" if citation_verification["hallucinated_identifier_count"]
                    else "CITATION_EXTERNAL_LINK_REMOVED"
                ),
            ))
        else:
            events.append(RuntimeEvent(
                step + 1, "citation_verification", "completed",
                purpose="Verified DOI/PMID identifiers against this turn's source outputs.",
            ))
        citations = citations_from_output({"data": [item.get("data") for item in raw_outputs]})
        releases = sorted({str(item.get("meta", {}).get("data_release")) for item in raw_outputs if item.get("meta", {}).get("data_release")})
        evidence_package = _build_evidence_package(raw_outputs, events, citations)
        control_loop["model_calls"] = model_calls
        control_loop["repair_rounds"] = len(validation_errors) if "validation_errors" in locals() else 0
        control_loop["terminal_status"] = (
            "degrade" if any(event.kind == "degrade" for event in events)
            else "clarify" if any(event.kind == "clarification" for event in events)
            else "completed"
        )
        evidence_package["control_loop"] = control_loop
        evidence_package["citation_verification"] = citation_verification
        evidence_package["grounding_verification"] = grounding_verification
        evidence_package["neurosymbolic_evidence"] = neural_contract
        corpus_output = outputs_by_skill.get("literature-corpus-metrics", {})
        corpus_data = corpus_output.get("data", {}) if isinstance(corpus_output, dict) else {}
        if isinstance(corpus_data, dict):
            evidence_package["literature_corpus_metrics"] = {
                key: corpus_data.get(key)
                for key in ("metric_contract_version", "unique_paper_count", "relevant_record_count", "publication_year_counts", "quality")
                if key in corpus_data
            }
        model_unavailable = any(event.status in {"unavailable", "resource_unavailable"} for event in events)
        clarification_returned = any(event.kind == "clarification" for event in events)
        degraded = any(event.kind == "degrade" for event in events)
        status = (
            "resource_unavailable" if model_unavailable
            else "clarification_required" if clarification_returned
            else "degraded" if degraded
            else "completed" if tools_used else "model_unavailable"
        )
        turn = HermesTurn(final_answer, request_id, tools_used, citations, events, status, releases, evidence_package)
        self._write_runtime_audit(question, turn, turn_started, model_calls=model_calls,
                                  run_source=run_source, evaluation_run_id=evaluation_run_id,
                                  control_loop=control_loop)
        return turn


def public_trace(turn: HermesTurn) -> dict[str, Any]:
    return {"runtime": "pc-fria-hermes-prototype", "status": turn.status,
            "events": [asdict(event) for event in turn.events], "data_releases": turn.data_releases,
            "evidence_package": turn.evidence_package,
            "limits": {"direct_database_access": False, "shell_access": False, "network_access": False}}




