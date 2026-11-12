"""Bounded multi-step plans for cross-source fusion research questions."""
from __future__ import annotations

import re
import os
from dataclasses import dataclass, field
from typing import Any

from skill_executor import SkillRegistry


FUSION = re.compile(r"(?<![A-Za-z0-9])([A-Za-z0-9]+)\s*(?:--|::|[-–—:/|])\s*([A-Za-z0-9]+)(?![A-Za-z0-9])")

# This is deliberately a short, reviewed compatibility map rather than an
# attempt to infer arbitrary gene symbols from spelling.  A broad fuzzy match
# would turn an unknown symbol into an apparently observed fusion, which is a
# worse failure mode than asking the user to confirm it.
LEGACY_GENE_ALIASES = {"EWS": "EWSR1"}
KNOWN_GENE_PAIR_TYPOS = {
    ("EWSR1", "FL11"): "EWSR1--FLI1",
}


@dataclass(frozen=True)
class ResearchStep:
    skill: str
    arguments: dict[str, Any]
    purpose: str


@dataclass(frozen=True)
class ResearchPlan:
    intent: str
    entity_type: str
    entity_id: str
    steps: list[ResearchStep] = field(default_factory=list)
    output: str = "research_brief_with_citations"
    source: str = "deterministic-research-planner"


class ResearchPlanner:
    MAX_STEPS = 4

    def __init__(self, registry: SkillRegistry, rag_enabled: bool | None = None):
        self.available = set(registry.names())
        self.rag_enabled = (
            os.getenv("RAG_ENABLED", "false").lower() in {"1", "true", "yes", "on"}
            if rag_enabled is None else rag_enabled
        )

    def plan(self, question: str) -> ResearchPlan | None:
        lower = question.lower()
        asks_for_counts = (
            any(token in lower for token in ("gene pair", "基因对", "isoform", "异构体"))
            and any(token in lower for token in ("多少", "几个", "数量", "count", "how many"))
        )
        asks_for_latest_literature_event = (
            any(token in lower for token in ("最新", "latest", "newest"))
            and any(token in lower for token in ("文献", "论文", "literature", "paper", "pubmed"))
            and any(token in lower for token in ("融合", "fusion", "gene pair", "基因对"))
        )
        asks_for_breast_literature_pairs = (
            any(token in lower for token in ("乳腺癌", "breast cancer", "breast carcinoma", "mammary carcinoma"))
            and any(token in lower for token in ("文献", "论文", "literature", "paper", "pubmed"))
            and any(token in lower for token in ("融合", "fusion", "gene pair", "基因对"))
        )
        semantic_operations: list[str] = []
        if asks_for_counts:
            semantic_operations.append("atlas_counts")
        if asks_for_latest_literature_event:
            semantic_operations.append("latest_literature_fusion_event")
        if asks_for_breast_literature_pairs:
            semantic_operations.append("literature_breast_cancer_fusion_events")
        if semantic_operations and "semantic-query" in self.available:
            return ResearchPlan(
                "bounded_atlas_and_literature_query", "corpus", "current_release",
                [ResearchStep(
                    "semantic-query", {"operations": semantic_operations},
                    "Execute the requested bounded atlas statistics and chronological literature operations.",
                )],
                output=(
                    "deterministic_semantic_query_summary"
                    if asks_for_breast_literature_pairs else "deterministic_atlas_latest_summary"
                ),
            )
        overview_steps: list[ResearchStep] = []
        if asks_for_counts and "atlas-overview" in self.available:
            overview_steps.append(ResearchStep("atlas-overview", {}, "Read the current atlas totals."))
        if asks_for_latest_literature_event and "latest-literature-fusion-event" in self.available:
            overview_steps.append(ResearchStep("latest-literature-fusion-event", {}, "Read the newest explicit fusion event."))
        if overview_steps:
            return ResearchPlan("atlas_overview_and_latest_literature_event", "corpus", "current_release", overview_steps, output="deterministic_atlas_latest_summary")
        global_literature_pairs = any(token in lower for token in (
            "文献涉及哪些基因对", "文献中有哪些基因对", "文献覆盖哪些融合",
            "literature gene pairs", "fusions in the literature",
        ))
        if global_literature_pairs and "literature-gene-pairs" in self.available:
            return ResearchPlan(
                "list_literature_gene_pairs", "corpus", "imported_literature",
                [ResearchStep(
                    "literature-gene-pairs", {"limit": 100},
                    "List gene pairs represented in the imported literature corpus.",
                )],
                output="bounded_literature_coverage_summary",
            )
        match = FUSION.search(question)
        if not match:
            return None
        asks_existence = any(token in lower for token in (
            "是否存在", "有没有", "存在吗", "是否收录", "is there", "does .* exist", "in database",
        ))
        if asks_existence and "search-fusions" in self.available:
            left = LEGACY_GENE_ALIASES.get(match.group(1).upper(), match.group(1).upper())
            pair = f"{left}--{match.group(2).upper()}"
            return ResearchPlan(
                "verify_fusion_gene_pair_existence", "gene_pair", f"{left}|{match.group(2).upper()}",
                [ResearchStep(
                    "search-fusions",
                    {"query": pair, "cancer": "", "min_cell_lines": 0, "normal_status": None, "limit": 5, "offset": 0},
                    "Search the current atlas for the requested direction-preserving gene pair.",
                )],
                output="deterministic_fusion_search_summary",
            )
        synthesis = any(token in lower for token in (
            "研究支持", "综合证据", "文献综合", "研究全貌", "深入分析", "证据是否一致",
            "证据一致", "研究简报", "综合说明", "总结", "原文段落", "区分",
            "claim", "neo4j", "rag",
            "synthesize", "research support", "overall evidence", "consistent evidence",
            "mechanistic evidence", "functional evidence", "research brief",
        ))
        if not synthesis:
            return None
        pair = f"{match.group(1).upper()}|{match.group(2).upper()}"
        steps = []
        if "research-brief" in self.available:
            steps.append(ResearchStep(
                "research-brief", {"gene_pair_id": pair},
                "Retrieve atlas observations, structure, cancer contexts and normal background.",
            ))
        if self.rag_enabled and "fusion-rag-search" in self.available:
            steps.append(ResearchStep(
                "fusion-rag-search", {"query": question, "gene_pair_id": pair, "top_k": 10},
                "Retrieve semantically relevant passages and expand their Neo4j evidence neighborhood.",
            ))
        if "literature-understanding" in self.available:
            steps.append(ResearchStep(
                "literature-understanding", {"gene_pair_id": pair, "limit": 50},
                "Organize paragraph-grounded claims, interpretation readiness and cross-source consistency.",
            ))
        elif "literature-claim-search" in self.available:
            steps.append(ResearchStep(
                "literature-claim-search",
                {"gene_pair_id": pair, "evidence_types": "", "polarity": None, "limit": 50},
                "Retrieve typed, source-grounded literature claim candidates.",
            ))
        # fusion-rag-search already expands the bounded Neo4j neighborhood.  Running the
        # legacy SQLite graph-neighborhood skill as well duplicates that work and can
        # exceed the request deadline on the full atlas.
        if (not self.rag_enabled and
                any(token in lower for token in ("图谱", "关系", "graph", "neighborhood")) and
                "graph-neighborhood" in self.available):
            steps.append(ResearchStep(
                "graph-neighborhood",
                {"entity_type": "gene_pair", "entity_id": pair, "limit": 50},
                "Retrieve the bounded evidence graph neighborhood.",
            ))
        if len(steps) < 2:
            return None
        return ResearchPlan("synthesize_evidence", "gene_pair", pair, steps[: self.MAX_STEPS])


def normalize_question_gene_aliases(question: str) -> str:
    """Canonicalize only reviewed legacy gene aliases in explicit fusion strings."""
    def replace(match: re.Match[str]) -> str:
        left = match.group(1)
        canonical_left = LEGACY_GENE_ALIASES.get(left.upper(), left.upper())
        if canonical_left == left.upper():
            return match.group(0)
        return f"{canonical_left}--{match.group(2).upper()}"

    return FUSION.sub(replace, question)


def clarification_for_question(question: str, language: str = "zh") -> str | None:
    """Return a bounded clarification when a common scientific denominator is missing."""
    lower = question.lower()
    fusion_match = FUSION.search(question)
    if fusion_match:
        left, right = fusion_match.group(1).upper(), fusion_match.group(2).upper()
        canonical_left = LEGACY_GENE_ALIASES.get(left, left)
        suggested = KNOWN_GENE_PAIR_TYPOS.get((canonical_left, right))
        if suggested:
            if language == "zh":
                return f"请确认基因对符号：`{left}--{right}` 可能是 `{suggested}`。确认后我再按该标准符号检索。"
            return f"Please confirm the gene-pair symbol: `{left}--{right}` may mean `{suggested}`. I can query after confirmation."

    subjective_reliability = any(token in lower for token in (
        "最可靠", "可靠的融合", "值得关注", "临床意义", "临床价值", "临床相关",
        "most reliable", "most promising", "worth attention", "clinical significance", "clinical relevance",
    ))
    if subjective_reliability:
        if language == "zh":
            return "请明确判断标准：可按支持样本数、跨样本重复观察数、细胞系数、文献证据类型，或指定癌种与阈值筛选；“可靠/值得关注/临床意义”不能由系统自行定义。"
        return "Please define the criterion: supporting samples, cross-sample observations, cell lines, literature evidence type, and any cancer or threshold. The system cannot define “reliable”, “promising”, or “clinical significance” on its own."

    case_terms = ("病例", "病人", "患者", "case", "cases", "patient", "patients")
    cell_line_terms = ("细胞系", "cell line", "cell-line", "cellline")
    if any(term in lower for term in case_terms) and any(term in lower for term in cell_line_terms):
        if language == "zh":
            return "问题同时使用了“病例/患者”和“细胞系”两个不同实体层级。请确认要按患者样本统计，还是按癌细胞系统计，并给出所需阈值。"
        return "The question mixes patient cases and cancer cell lines, which are different entity levels. Please specify which one to count and the desired threshold."

    sample_threshold_terms = ("支持样本", "supporting sample", "supporting samples")
    threshold_operators = ("大于", "小于", "不少于", "不超过", "超过", ">", "<", "at least", "at most", "more than", "less than")
    if any(term in lower for term in sample_threshold_terms) and any(term in lower for term in threshold_operators):
        if language == "zh":
            return "当前受控统计目录不能以“支持样本数阈值”直接筛选 gene pair。请改为按癌种返回排名结果，或说明是否接受仅按目录支持的细胞系阈值筛选。"
        return "The current controlled statistics catalog cannot filter gene pairs by a supporting-sample threshold. Please request a cancer-specific ranking instead, or state whether a catalog-supported cell-line threshold is acceptable."
    broad_pairs = any(token in lower for token in (
        "有哪些基因对", "有哪些融合", "列出所有融合", "which fusions", "list gene pairs",
    ))
    scoped = any(token in lower for token in (
        "癌种", "细胞系", "样本", "伙伴", "top", "排名", "文献", "证据", "正常", "全部", "all",
    ))
    scoped = scoped or re.search(r"前\s*\d+", lower) is not None
    if broad_pairs and not scoped:
        if language == "zh":
            return "请明确列举口径：需要全部 gene pair，还是按癌种/细胞系筛选，或按样本数、细胞系数、支持 reads 排名前 N？"
        return "Please specify the denominator: all gene pairs, a cancer/cell-line filter, or a top-N ranking by samples, cell lines, or supporting reads?"
    ambiguous_expression = (
        any(token in lower for token in ("表达最高", "平均表达", "highest expression", "mean expression"))
        and not any(token in lower for token in ("ffpm", "supporting reads", "支持 reads", "pooled", "mean ffpm", "max ffpm"))
    )
    if ambiguous_expression:
        if language == "zh":
            return "这里的“表达”需要明确口径：按 pooled、mean 或 max RECONSTRUCTED_FFPM，还是按 supporting reads？这些指标不是 TPM/FPKM。"
        return "Please define expression as pooled, mean, or max RECONSTRUCTED_FFPM, or supporting reads; these are not TPM/FPKM."
    ambiguous_frequency = (
        any(token in lower for token in ("最常见", "最多", "最高频", "most common", "most frequent"))
        and not any(token in lower for token in (
            "样本", "细胞系", "supporting reads", "支持 reads", "读段", "count_entities",
            "count_samples", "count_cell_lines",
        ))
    )
    if ambiguous_frequency:
        if language == "zh":
            return "这里的“最常见”需要明确统计口径：按基因对/断点/异构体的记录数、样本数、细胞系数，还是支持 reads？"
        return "Please define “most common” by entity records, samples, cell lines, or supporting reads."
    return None



