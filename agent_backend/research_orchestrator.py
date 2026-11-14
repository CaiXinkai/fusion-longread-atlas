"""Execute reviewed multi-Skill plans and synthesize evidence without invention."""
from __future__ import annotations

from dataclasses import dataclass
import re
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


ZH_EVIDENCE_TYPE = {
    "SAMPLE_DETECTION": "样本检测",
    "FUNCTIONAL_ASSAY": "功能实验候选",
    "CLINICAL_ASSOCIATION": "临床关联候选",
    "COMPUTATIONAL_PREDICTION": "计算预测",
    "LITERATURE_MENTION": "一般文献提及",
    "METHOD": "方法描述",
    "UNCLASSIFIED": "未分类",
}
ZH_ROLE = {
    "AUTHOR_RESULT": "作者结果", "AUTHOR_CONCLUSION": "作者结论", "METHOD": "方法",
    "BACKGROUND": "研究背景", "CITED_RESULT": "引用的既往结果", "HYPOTHESIS": "研究假设",
    "UNKNOWN": "未判定",
}
ZH_TIER = {
    "OBSERVATIONAL_TIER_A": "A级观察证据（跨癌种观测）",
    "OBSERVATIONAL_TIER_B": "B级观察证据（重复样本或细胞系观测）",
    "OBSERVATIONAL_TIER_C": "C级观察证据（单一样本背景）",
    "OBSERVATIONAL_LIMITED": "信息不完整的观察证据",
}
ZH_NORMAL = {
    "DETECTED_EXACT_ISOFORM": "检测到完全匹配的正常组织异构体",
    "RELATED_EVIDENCE_ONLY": "仅有相关正常背景证据",
    "NOT_DETECTED_IN_TESTED_NORMAL_DATA": "在本数据库收集的正常数据中未检测出该融合",
    "UNTESTED": "尚未评估正常背景",
}


def _clean_sentence(value: Any) -> str:
    return re.sub(r"<[^>]+>", "", str(value or "")).strip()


def _representative_claims(claims: list[dict[str, Any]], limit: int = 6) -> list[dict[str, Any]]:
    """Prefer evidence and independent-source diversity over raw Claim order."""
    priorities = (
        ("SAMPLE_DETECTION", "AUTHOR_RESULT"),
        ("SAMPLE_DETECTION", "METHOD"),
        ("FUNCTIONAL_ASSAY", "AUTHOR_RESULT"),
        ("CLINICAL_ASSOCIATION", "AUTHOR_RESULT"),
        ("LITERATURE_MENTION", "BACKGROUND"),
        ("LITERATURE_MENTION", "AUTHOR_RESULT"),
    )
    chosen: list[dict[str, Any]] = []
    used: set[int] = set()
    used_sources: set[str] = set()
    def source_key(item: dict[str, Any]) -> str:
        return str(item.get("doi") or item.get("pmid") or item.get("source_record_id") or "unknown")
    for evidence_type, role in priorities:
        for index, item in enumerate(claims):
            typed = item.get("claim", {})
            source = source_key(item)
            if (index not in used and source not in used_sources
                    and typed.get("evidence_type") == evidence_type and typed.get("discourse_role") == role):
                chosen.append(item)
                used.add(index)
                used_sources.add(source)
                break
        if len(chosen) >= limit:
            return chosen
    for index, item in enumerate(claims):
        source = source_key(item)
        if index not in used and source not in used_sources:
            chosen.append(item)
            used_sources.add(source)
        if len(chosen) >= limit:
            break
    for index, item in enumerate(claims):
        if index not in used and item not in chosen:
            chosen.append(item)
        if len(chosen) >= limit:
            break
    return chosen


def _claim_lines(claims: list[dict[str, Any]], language: str, limit: int = 6) -> list[str]:
    lines = []
    for index, item in enumerate(_representative_claims(claims, limit), 1):
        typed = item.get("claim", {})
        source = item.get("doi") or item.get("pmid") or item.get("source_record_id") or "unknown source"
        sentence = _clean_sentence(item.get("sentence"))
        if language == "zh":
            evidence_label = ZH_EVIDENCE_TYPE.get(typed.get("evidence_type"), "其他证据候选")
            role_label = ZH_ROLE.get(typed.get("discourse_role"), "未判定")
            lines.append(f"{index}. {evidence_label}｜{role_label}｜来源 {source}\n   {sentence}")
        else:
            lines.append(f"{index}. {typed.get('evidence_type', 'UNCLASSIFIED')} | {typed.get('discourse_role', 'UNKNOWN')} | {source}\n   {sentence}")
    return lines


def _zh_counts(counts: dict[str, Any], labels: dict[str, str]) -> str:
    rendered = [f"{labels.get(key, key)} {value} 条" for key, value in counts.items() if value]
    return "；".join(rendered) if rendered else "无可分类记录"


def synthesize_research_execution(execution: ResearchExecution, language: str) -> str:
    atlas_payload = execution.outputs.get("research-brief", {})
    claim_payload = execution.outputs.get("literature-understanding") or execution.outputs.get("literature-claim-search", {})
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
    returned_claim_count = len(claims)
    total_candidate_count = literature.get("candidate_count", returned_claim_count)
    readiness = literature.get("interpretation_readiness") or {}
    study_summary = literature.get("study_summary") or {}
    affirmed = sum(1 for item in claims if item.get("claim", {}).get("polarity") == "AFFIRMED")
    negated = sum(1 for item in claims if item.get("claim", {}).get("polarity") == "NEGATED")
    uncertain = sum(1 for item in claims if item.get("claim", {}).get("certainty") == "UNCERTAIN")
    sources = {
        item.get("doi") or item.get("pmid") or item.get("source_record_id")
        for item in claims
        if item.get("doi") or item.get("pmid") or item.get("source_record_id")
    }
    claim_details = _claim_lines(claims, language)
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
    normal_parts = []
    for item in normal:
        status = item.get("evidence_status")
        label_text = ZH_NORMAL.get(status, status)
        if status == "NOT_DETECTED_IN_TESTED_NORMAL_DATA":
            normal_parts.append(label_text)
        else:
            normal_parts.append(f"{label_text} {item.get('isoform_count')} 个异构体")
    normal_text = "；".join(normal_parts) or "当前没有正常背景注释"
    role_text = _zh_counts(role_counts, ZH_ROLE)
    evidence_rows = "\n".join(
        f"| {ZH_EVIDENCE_TYPE.get(key, '其他')} | {value} |"
        for key, value in counts.items() if value
    ) or "| 暂无可分类记录 | 0 |"
    tier_text = ZH_TIER.get(evidence.get("evidence_tier"), "当前无法分级")
    if negated:
        consistency = (
            f"返回记录中同时存在 {affirmed} 条肯定候选和 {negated} 条否定候选，存在表面分歧；"
            "需要回到原文核对研究对象、实验条件和结局指标后才能判断是否真正矛盾。"
        )
    elif affirmed:
        consistency = (
            f"返回记录中有 {affirmed} 条肯定候选，未检出明确否定候选，方向上暂未看到直接冲突。"
        )
    else:
        consistency = "当前返回结果不足以判断研究结论是否一致。"
    return (
        f"{label}：多来源研究简报\n\n"
        f"总体判断\n{consistency}\n\n---\n\n"
        f"1. 图谱中的观测证据\n"
        "| 项目 | 当前图谱结果 |\n|---|---|\n"
        f"| 观察范围 | {tier_text} |\n"
        f"| 癌症样本 | {evidence.get('cancer_sample_count', 0)} 个 |\n"
        f"| 细胞系 | {evidence.get('cancer_cell_line_count', 0)} 个 |\n"
        f"| 融合断点 | {structure.get('breakpoint_count', 0)} 个 |\n"
        f"| 融合转录本 | {structure.get('isoform_count', 0)} 个 |\n"
        f"| 癌种背景 | {context_text} |\n"
        f"| 正常组织背景 | {normal_text} |\n\n---\n\n"
        f"2. 文献证据构成\n"
        f"当前库中共匹配 {total_candidate_count} 条自动分类候选；本次取前 {returned_claim_count} 条进行综合，归并为 "
        f"{study_summary.get('independent_study_count', len(sources))} 篇独立文献；一句话或一个 Claim 不按一项独立研究计算。\n"
        "| 证据类别 | 候选记录数 |\n|---|---:|\n"
        f"{evidence_rows}\n\n"
        f"论文语境包括：{role_text}。方向性为：肯定 {affirmed} 条、否定 {negated} 条、明确不确定 {uncertain} 条。\n\n---\n\n"
        "3. 代表性原文证据\n" + ("\n".join(claim_details) or "当前未返回可分类的文献证据。")
        + "\n\n---\n\n4. 证据边界\n"
        f"其中有 {study_summary.get('studies_with_paragraph_context', 0)} 篇文献至少有一条 Claim 关联到原文段落；"
        f"按 Claim 计，有 {readiness.get('paragraph_linked_claims', 0)} 条关联到原文段落，"
        f"{readiness.get('sentence_only_claims', len(claims))} 条仍只有句子上下文；"
        f"满足段落、实验设计、结果且经人工接受的功能 Claim 为 {readiness.get('reviewed_functional_claims_with_context', 0)} 条。"
        "这些文献记录目前仍以规则自动分类的待审核候选为主。样本中检出融合、论文背景提及融合、"
        "临床相关性描述和功能实验属于不同证据层级，不能合并为同一种“研究支持”。"
        "只有回看全文中的实验设计、对照、样本和结果后，功能实验候选才能升级为经审核的功能或机制证据。"
    )

