"""Execute reviewed multi-Skill plans and synthesize evidence without invention."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from research_planner import ResearchPlan
from skill_executor import ExecutionRecord, SkillExecutor


@dataclass
class ResearchExecution:
    plan: ResearchPlan
    outputs: dict[str, dict[str, Any]]
    records: list[ExecutionRecord]


class ResearchOrchestrator:
    def __init__(self, executor: SkillExecutor):
        self.executor = executor

    def execute(self, plan: ResearchPlan, request_id: str) -> ResearchExecution:
        outputs: dict[str, dict[str, Any]] = {}
        records = []
        for index, step in enumerate(plan.steps, 1):
            result = self.executor.execute(
                step.skill, step.arguments,
                execution_id=f"{request_id}-research-{index}",
            )
            outputs[step.skill] = result.output
            records.append(result.record)
        return ResearchExecution(plan, outputs, records)


def _claim_lines(claims: list[dict[str, Any]], limit: int = 8) -> list[str]:
    lines = []
    for index, item in enumerate(claims[:limit], 1):
        typed = item.get("claim", {})
        source = item.get("doi") or item.get("pmid") or item.get("source_record_id") or "unknown source"
        sentence = str(item.get("sentence") or "").strip()
        lines.append(
            f"{index}. [{typed.get('evidence_type', 'UNCLASSIFIED')}/"
            f"{typed.get('discourse_role', 'UNKNOWN')}/"
            f"{typed.get('polarity', 'UNKNOWN')}] {source}: {sentence}"
        )
    return lines


def synthesize_research_execution(execution: ResearchExecution, language: str) -> str:
    atlas_payload = execution.outputs.get("research-brief", {})
    claim_payload = execution.outputs.get("literature-claim-search", {})
    atlas = atlas_payload.get("data") or {}
    literature = claim_payload.get("data") or {}
    identity = atlas.get("identity") or literature.get("gene_pair") or {}
    label = identity.get("fusion_name") or identity.get("gene_pair_id") or execution.plan.entity_id
    evidence = atlas.get("evidence_profile") or {}
    structure = atlas.get("structural_summary") or {}
    contexts = atlas.get("cancer_contexts") or []
    normal = atlas.get("normal_background") or []
    counts = literature.get("counts_by_evidence_type") or {}
    role_counts = literature.get("counts_by_discourse_role") or {}
    claims = literature.get("claims") or []
    affirmed = sum(1 for item in claims if item.get("claim", {}).get("polarity") == "AFFIRMED")
    negated = sum(1 for item in claims if item.get("claim", {}).get("polarity") == "NEGATED")
    uncertain = sum(1 for item in claims if item.get("claim", {}).get("certainty") == "UNCERTAIN")
    sources = {
        item.get("doi") or item.get("pmid") or item.get("source_record_id")
        for item in claims
        if item.get("doi") or item.get("pmid") or item.get("source_record_id")
    }
    claim_details = _claim_lines(claims)
    if language != "zh":
        return (
            f"Research brief for {label}\n\n"
            f"Atlas observations: tier={evidence.get('evidence_tier', 'unavailable')}; "
            f"samples={evidence.get('cancer_sample_count', 0)}, cell lines={evidence.get('cancer_cell_line_count', 0)}, "
            f"breakpoints={structure.get('breakpoint_count', 0)}, isoforms={structure.get('isoform_count', 0)}.\n\n"
            f"Imported literature: {literature.get('candidate_count', 0)} typed candidates from {len(sources)} returned sources; "
            f"types={counts}; discourse roles={role_counts}; affirmed={affirmed}, negated={negated}, uncertain={uncertain}.\n\n"
            "Representative source statements:\n" + ("\n".join(claim_details) or "No typed claims were returned.")
            + "\n\nInterpretation boundary: atlas observations and literature claims are separate. Rule-derived claims require source review; counts do not establish mechanism, pathogenicity, prevalence, or clinical actionability."
        )
    context_text = "、".join(str(item.get("cancer")) for item in contexts[:5] if item.get("cancer")) or "当前返回结果未提供"
    normal_text = "、".join(
        f"{item.get('evidence_status')}={item.get('isoform_count')}" for item in normal
    ) or "未注释"
    return (
        f"{label} 多来源研究简报\n\n"
        f"一、Atlas观测\n观测等级={evidence.get('evidence_tier', '不可用')}；"
        f"癌症样本={evidence.get('cancer_sample_count', 0)}，细胞系={evidence.get('cancer_cell_line_count', 0)}，"
        f"breakpoint={structure.get('breakpoint_count', 0)}，isoform={structure.get('isoform_count', 0)}。"
        f"数据库癌种背景：{context_text}；正常背景：{normal_text}。\n\n"
        f"二、导入文献Claim\n当前返回 {literature.get('candidate_count', 0)} 条分类候选，涉及 {len(sources)} 个返回来源。"
        f"按证据类型：{counts}；按话语角色：{role_counts}；肯定={affirmed}，否定={negated}，不确定={uncertain}。\n\n"
        "三、代表性可核查原句\n" + ("\n".join(claim_details) or "未返回可分类的文献Claim。")
        + "\n\n四、结论边界\nAtlas样本观测与文献Claim已分开报告。规则分类仅用于候选整理，"
        "在原文审核前不能升级成功能、机制、致病性或临床证据；当前计数也不是人群患病率。"
    )
