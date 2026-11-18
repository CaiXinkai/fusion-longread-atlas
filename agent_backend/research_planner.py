"""Bounded multi-step plans for cross-source fusion research questions."""
from __future__ import annotations

import os
import json
import re
from dataclasses import dataclass, field
from typing import Any

from skill_executor import SkillRegistry


FUSION = re.compile(r"(?<![A-Za-z0-9])([A-Za-z0-9]+)\s*(?:--|::|[-–—:/|／])\s*([A-Za-z0-9]+)(?![A-Za-z0-9])")

# This is deliberately a short, reviewed compatibility map rather than an
# attempt to infer arbitrary gene symbols from spelling.  A broad fuzzy match
# would turn an unknown symbol into an apparently observed fusion, which is a
# worse failure mode than asking the user to confirm it.
LEGACY_GENE_ALIASES = {"EWS": "EWSR1"}
KNOWN_GENE_PAIR_TYPOS = {
    ("EWSR1", "FL11"): "EWSR1--FLI1",
    ("EM4", "ALK"): "EML4--ALK",
}

# Cancer labels are normalized only through this reviewed vocabulary. The
# planner never treats arbitrary disease prose as a database filter.
CANCER_SCOPE_ALIASES = {
    "乳腺癌": "BRCA", "breast cancer": "BRCA", "breast carcinoma": "BRCA", "mammary carcinoma": "BRCA",
    "肺腺癌": "LUAD", "lung adenocarcinoma": "LUAD",
    "肺鳞癌": "LUSC", "lung squamous cell carcinoma": "LUSC",
    "胰腺癌": "PAAD", "pancreatic cancer": "PAAD",
    "卵巢癌": "OV", "ovarian cancer": "OV",
    "结直肠癌": "COAD", "colon cancer": "COAD",
    "胃癌": "STAD", "gastric cancer": "STAD",
    "前列腺癌": "PRAD", "prostate cancer": "PRAD",
    "肝癌": "LIHC", "hepatocellular carcinoma": "LIHC",
    "肾透明细胞癌": "KIRC", "renal clear cell carcinoma": "KIRC",
    "宫颈癌": "CESC", "cervical cancer": "CESC",
    "黑色素瘤": "SKCM", "melanoma": "SKCM",
}
CANCER_CODES = tuple(sorted(set(CANCER_SCOPE_ALIASES.values()), key=len, reverse=True))


def cancer_scope_from_question(question: str) -> str | None:
    """Resolve only reviewed cancer names/codes to Atlas cancer labels."""
    code_match = re.search(
        r"\b(" + "|".join(re.escape(code) for code in CANCER_CODES) + r")\b",
        question,
        re.I,
    )
    if code_match:
        return code_match.group(1).upper()
    lower = question.lower()
    for alias, code in sorted(CANCER_SCOPE_ALIASES.items(), key=lambda item: len(item[0]), reverse=True):
        if alias in lower:
            return code
    return None


CELL_LINE_IDENTIFIER = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z]{1,8}(?:[-_ ]?\d{1,5}[A-Za-z]?))(?![A-Za-z0-9])"
)


def cell_line_scope_from_question(question: str) -> str | None:
    """Extract a cell-line-like identifier only in an explicit cell-line scope."""
    if FUSION.search(question):
        return None
    lower = question.lower()
    for match in CELL_LINE_IDENTIFIER.finditer(question):
        before = lower[max(0, match.start() - 18):match.start()]
        after = lower[match.end():match.end() + 12]
        if (
            "cell line" in before or "细胞系" in before
            or after.startswith("中") or after.startswith("细胞")
            or after.startswith(" cells") or before.rstrip().endswith("in")
        ):
            return match.group(1)
    return None


_DATE_RANGE = re.compile(
    r"(?P<start>\d{4}-\d{1,2}-\d{1,2})\s*(?:到|至|~|—|–|to)\s*(?P<end>\d{4}-\d{1,2}-\d{1,2})",
    re.IGNORECASE,
)


def literature_date_scope_from_question(question: str) -> tuple[str, str] | None:
    match = _DATE_RANGE.search(question)
    if not match:
        return None
    try:
        start = __import__("datetime").date.fromisoformat(match.group("start")).isoformat()
        end = __import__("datetime").date.fromisoformat(match.group("end")).isoformat()
    except ValueError:
        return None
    return start, end


def asks_for_literature_corpus_count(question: str) -> bool:
    lower = question.lower()
    return (any(token in lower for token in ("论文", "文献", "paper", "literature", "pubmed", "article"))
        and any(token in lower for token in ("多少篇", "几篇", "论文数", "文献数", "文章数", "paper count", "literature count", "how many papers", "how many articles")))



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

    def _catalog_aggregate_plan(self, question: str) -> ResearchPlan | None:
        """Build a small, reviewed plan for unambiguous Atlas aggregations.

        This is deliberately a parser for the *catalog vocabulary*, not a
        replacement for the general model planner.  It prevents simple,
        already-unambiguous requests from depending on an external model just
        to spell a fixed metric or dimension.  Questions outside these
        templates still proceed to the bounded LLM planner.
        """
        if "semantic-plan" not in self.available:
            return None
        lower = question.lower()
        entity_level = (
            "isoform" if any(token in lower for token in ("isoform", "异构体")) else
            "breakpoint" if any(token in lower for token in ("breakpoint", "断点")) else
            "gene_pair" if any(token in lower for token in ("gene pair", "基因对", "融合基因对")) else
            None
        )
        if entity_level is None:
            return None

        metric = (
            "mean_reconstructed_ffpm" if any(token in lower for token in (
                "reconstructed ffpm", "重建 ffpm", "mean ffpm", "平均 ffpm",
            )) else
            "total_supporting_reads" if any(token in lower for token in (
                "supporting reads", "支持 reads", "支持读段", "reads 总数",
            )) else
            "cross_sample_reproducibility" if any(token in lower for token in (
                "跨样本", "重复观察", "重复性", "cross-sample", "reproducibility",
            )) else
            "supporting_cell_line_count" if any(token in lower for token in (
                "支持细胞系", "supporting cell line", "supporting cell lines",
            )) else
            "supporting_sample_count" if any(token in lower for token in (
                "支持样本", "样本支持", "supporting sample", "supporting samples", "sample support",
            )) else
            "distinct_entities" if any(token in lower for token in (
                "数量", "多少", "几个", "number", "count", "how many", "最多", "最高", "most",
            )) else
            None
        )
        if metric is None:
            return None

        dimension_tokens = (
            ("cancer", ("癌种", "cancer type", "by cancer", "cancer types")),
            ("cell_line", ("细胞系", "cell line", "cell-line", "cell lines")),
            ("project", ("项目", "project", "projects")),
            ("platform", ("测序平台", "平台", "platform", "platforms")),
            ("cohort", ("cohort", "队列")),
            ("splice_type", ("剪接类型", "splice type", "splice-type")),
        )
        group_by = [
            dimension for dimension, tokens in dimension_tokens
            if any(token in lower for token in tokens)
        ]
        # "supporting cell-line count" names a metric, not an extra requested
        # grouping.  Keeping cell_line here would silently change "by cancer"
        # into a cancer-by-cell-line table.
        if metric == "supporting_cell_line_count" and "cell_line" in group_by:
            group_by.remove("cell_line")
        # A request for the leading named entity within another grouping needs
        # an identity dimension; a request ranking groups (e.g. cell lines)
        # does not.  The distinction avoids changing the denominator.
        asks_entity_identity = (
            (any(token in lower for token in ("哪些 isoform", "which isoform", "哪些异构体")))
            or (any(token in lower for token in ("第一名", "top fusion", "top gene pair", "leading fusion")))
            or (len(group_by) == 1 and group_by[0] == "cancer"
                and any(token in lower for token in ("融合基因对", "gene pair", "fusion"))
                and any(token in lower for token in ("最多", "最高", "top", "leading")))
            or any(token in lower for token in (
                "各融合基因对", "每个融合基因对", "each gene pair", "all gene pairs",
            ))
            or ("cancer" in group_by and any(token in lower for token in (
                "癌种和 gene pair", "cancer and gene pair", "癌种和基因对",
            )))
        )
        if asks_entity_identity and "entity_id" not in group_by:
            group_by.append("entity_id")

        filters: dict[str, str] = {}
        if any(token in lower for token in ("cancer 队列", "cancer cohort")):
            filters["cohort"] = "Cancer"
        if any(token in lower for token in ("normal 队列", "normal cohort")):
            filters["cohort"] = "Normal"
        if "cohort" in filters and "cohort" in group_by:
            group_by.remove("cohort")
        # These compact, controlled identifiers occur in routine Atlas
        # questions.  Unknown free text remains with the model, which can ask
        # for clarification rather than silently treating a label as a filter.
        cancer_match = re.search(r"\b(LUAD|LUSC|BRCA|PAAD|OV|COAD|STAD|PRAD|LIHC|KIRC|CESC|ESCC|LAML|LCML|B-ALL|NB|SKCM)\b", question, re.I)
        if cancer_match:
            filters["cancer"] = cancer_match.group(1).upper()
        cell_line_match = re.search(r"\b(K562)\b", question, re.I)
        if cell_line_match:
            filters["cell_line"] = cell_line_match.group(1).upper()

        if not group_by:
            # A concrete filter plus an entity/metric is still a valid
            # aggregate; otherwise leave exact global totals to semantic-query.
            if not filters:
                return None
        top_match = re.search(r"(?:前|top)\s*(\d+)", lower)
        chinese_top_limits = {"前一": 1, "前二": 2, "前三": 3, "前五": 5, "前十": 10}
        limit = (
            int(top_match.group(1)) if top_match else
            next((value for token, value in chinese_top_limits.items() if token in lower), 20)
        )
        step: dict[str, Any] = {
            "id": "catalog_aggregate",
            "source": "atlas",
            "operation": "aggregate",
            "entity_level": entity_level,
            "group_by": group_by,
            "metrics": [metric],
            "filters": filters,
            "limit": min(max(limit, 1), 100),
        }
        if "entity_id" in group_by and len(group_by) == 2 and any(
            token in lower for token in ("第一名", "top 1", "leading", "最多", "最高")
        ):
            step["per_group_limit"] = 1
        return ResearchPlan(
            "catalog_defined_atlas_aggregate", entity_level, "catalog_aggregate",
            [ResearchStep(
                "semantic-plan",
                {"plan_json": json.dumps({"data_release": "current", "steps": [step]}, ensure_ascii=False)},
                "Execute a deterministic catalog-defined Atlas aggregation.",
            )],
            output="deterministic_semantic_plan_summary",
        )

    def _cancer_scoped_evidence_plan(self, question: str) -> ResearchPlan | None:
        """Plan a bounded Atlas-plus-literature answer for a named cancer."""
        cancer = cancer_scope_from_question(question)
        lower = question.lower()
        fusion_topic = any(token in lower for token in (
            "融合", "fusion", "gene pair", "基因对", "融合基因",
        ))
        evidence_topic = any(token in lower for token in (
            "报道", "文献", "论文", "证据", "相关", "关联", "通路", "机制",
            "immune", "immun", "interferon", "cytokine", "inflamm",
            "pathway", "mechanism", "resistance", "functional",
        ))
        if not (cancer and fusion_topic and evidence_topic):
            return None
        if not (self.rag_enabled and {"search-fusions", "fusion-rag-search"} <= self.available):
            return None
        return ResearchPlan(
            "cancer_scoped_fusion_evidence",
            "cancer",
            cancer,
            [
                ResearchStep(
                    "search-fusions",
                    {
                        "query": "", "cancer": cancer, "min_cell_lines": 0,
                        "normal_status": None, "limit": 100, "offset": 0,
                    },
                    "List up to 100 Atlas fusion gene pairs observed in the requested cancer scope.",
                ),
                ResearchStep(
                    "fusion-rag-search",
                    {"query": question, "gene_pair_id": None, "top_k": 20},
                    "Retrieve bounded literature passages about the requested pathway or mechanism.",
                ),
            ],
            output="research_brief_with_citations",
        )

    def _cell_line_scoped_evidence_plan(self, question: str) -> ResearchPlan | None:
        """Plan bounded Atlas and literature evidence for an explicit cell line."""
        cell_line = cell_line_scope_from_question(question)
        lower = question.lower()
        fusion_topic = any(token in lower for token in (
            "融合", "fusion", "gene pair", "基因对", "融合基因",
        ))
        evidence_topic = any(token in lower for token in (
            "报道", "文献", "论文", "证据", "相关", "关联", "通路", "机制",
            "临床", "致癌", "immune", "immun", "interferon", "cytokine",
            "inflamm", "pathway", "mechanism", "resistance", "functional",
            "clinical", "oncogen",
        ))
        if not (cell_line and fusion_topic and evidence_topic):
            return None
        if not (self.rag_enabled and {"semantic-plan", "fusion-rag-search"} <= self.available):
            return None
        plan = {
            "data_release": "current",
            "steps": [{
                "id": "cell_line_fusions",
                "source": "atlas",
                "operation": "aggregate",
                "entity_level": "gene_pair",
                "group_by": ["entity_id"],
                "metrics": ["supporting_sample_count"],
                "filters": {"cell_line": cell_line},
                "limit": 100,
            }],
        }
        return ResearchPlan(
            "cell_line_scoped_fusion_evidence",
            "cell_line",
            cell_line,
            [
                ResearchStep(
                    "semantic-plan",
                    {"plan_json": json.dumps(plan, ensure_ascii=False)},
                    "List up to 100 Atlas fusion gene pairs observed in the requested cell line.",
                ),
                ResearchStep(
                    "fusion-rag-search",
                    {"query": question, "gene_pair_id": None, "top_k": 20},
                    "Retrieve bounded literature passages about the requested clinical or pathway evidence.",
                ),
            ],
            output="research_brief_with_citations",
        )

    def plan(self, question: str) -> ResearchPlan | None:
        lower = question.lower()
        if asks_for_literature_corpus_count(question) and "literature-corpus-metrics" in self.available:
            scope = literature_date_scope_from_question(question)
            return ResearchPlan(
                "count_literature_corpus_papers", "literature_corpus", "daily_literature",
                [ResearchStep("literature-corpus-metrics",
                    {"date_from": scope[0] if scope else None, "date_to": scope[1] if scope else None},
                    "Count independently identified papers in the daily literature corpus.")],
                output="deterministic_literature_corpus_metrics_summary",
            )
        grouped_or_ranked_statistic = (
            any(token in lower for token in (
                "按", "不同", "各", "每", "排名", "top", "rank", "by ",
                "癌种", "cancer", "细胞系", "cell line", "项目", "project", "平台", "platform",
                "cohort", "队列", "剪接", "splice",
            ))
            or re.search(r"前\s*(?:\d+|一|二|三|五|十)", lower) is not None
        )
        asks_for_counts = (
            any(token in lower for token in ("gene pair", "基因对", "isoform", "异构体"))
            and any(token in lower for token in ("多少", "几个", "数量", "count", "how many"))
            and not grouped_or_ranked_statistic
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
        # Dedicated, fully deterministic semantic operations retain priority.
        # The broader evidence route is only for questions that need both the
        # cancer-scoped Atlas observations and retrieved literature passages.
        cancer_evidence_plan = self._cancer_scoped_evidence_plan(question)
        if cancer_evidence_plan is not None:
            return cancer_evidence_plan
        cell_line_evidence_plan = self._cell_line_scoped_evidence_plan(question)
        if cell_line_evidence_plan is not None:
            return cell_line_evidence_plan
        catalog_plan = self._catalog_aggregate_plan(question)
        if catalog_plan is not None:
            return catalog_plan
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
        left = LEGACY_GENE_ALIASES.get(match.group(1).upper(), match.group(1).upper())
        right = match.group(2).upper()
        pair = f"{left}|{right}"
        literature_evidence_request = any(token in lower for token in (
            "临床", "临床关联", "功能", "机制", "治疗", "药物", "疗效", "耐药", "通路", "证据",
            "clinical", "function", "functional", "mechanism", "therapy", "therapeutic", "drug",
            "response", "resistance", "pathway", "evidence",
        ))
        # A literature entity can be valid in Neo4j while absent from the Atlas
        # core release.  Start with the graph-RAG evidence and use the bounded
        # Atlas search only to report collection status; never send an unknown
        # external fusion directly to an Atlas-detail endpoint that returns 404.
        if literature_evidence_request and self.rag_enabled and "fusion-rag-search" in self.available:
            steps = [ResearchStep(
                "fusion-rag-search", {"query": question, "gene_pair_id": pair, "top_k": 10},
                "Retrieve source-grounded literature passages and their bounded evidence graph.",
            )]
            if "search-fusions" in self.available:
                steps.append(ResearchStep(
                    "search-fusions",
                    {"query": f"{left}--{right}", "cancer": "", "min_cell_lines": 0,
                     "normal_status": None, "limit": 5, "offset": 0},
                    "Check whether the exact direction-preserving pair is collected in the current Atlas release.",
                ))
            return ResearchPlan(
                "named_fusion_literature_evidence", "gene_pair", pair, steps,
                output="research_brief_with_citations",
            )
        asks_existence = any(token in lower for token in (
            "是否存在", "有没有", "存在吗", "是否收录", "is there", "does .* exist", "in database",
        ))
        if asks_existence and "search-fusions" in self.available:
            fusion_name = f"{left}--{right}"
            return ResearchPlan(
                "verify_fusion_gene_pair_existence", "gene_pair", pair,
                [ResearchStep(
                    "search-fusions",
                    {"query": fusion_name, "cancer": "", "min_cell_lines": 0, "normal_status": None, "limit": 5, "offset": 0},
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
        if canonical_left != left:
            if language == "zh":
                return (
                    f"`{left}` 是旧基因符号；我会将其规范化为 `{canonical_left}--{right}`。"
                    "请确认是否按该标准符号继续查询。"
                )
            return (
                f"`{left}` is a legacy symbol; I would normalize it to `{canonical_left}--{right}`. "
                "Please confirm that this is the intended canonical fusion before I query it."
            )
        suggested = KNOWN_GENE_PAIR_TYPOS.get((canonical_left, right))
        if suggested:
            if language == "zh":
                return f"请确认基因对符号：`{left}--{right}` 可能是 `{suggested}`。确认后我再按该标准符号检索。"
            return f"Please confirm the gene-pair symbol: `{left}--{right}` may mean `{suggested}`. I can query after confirmation."
        if any(token in lower for token in (
            "支持样本", "样本支持", "supporting sample", "supporting samples", "sample support",
        )):
            canonical_pair = f"{canonical_left}--{right}"
            if language == "zh":
                return (
                    f"已识别基因对 `{canonical_pair}`。当前受控统计目录尚不支持以单一基因对直接汇总支持样本数；"
                    "请确认是否改为查询该基因对的详细观测记录，或指定癌种后返回基因对排名。"
                )
            return (
                f"I recognized `{canonical_pair}`. The current controlled statistics catalog does not yet "
                "aggregate supporting samples for one named gene pair directly; please confirm whether to retrieve "
                "its detailed observations or specify a cancer-specific ranking."
            )

    if any(token in lower for token in ("突变负荷", "tumor mutation burden", "tmb")):
        return (
            "当前受控目录不含突变负荷这一分组维度。请改用癌种、样本或细胞系等已定义维度，或提供可审计的外部突变负荷数据源。"
            if language == "zh" else
            "The controlled catalog has no tumor-mutation-burden dimension. Please use a defined cancer, sample, or cell-line dimension, or provide an auditable external TMB source."
        )
    if any(token in lower for token in ("临床疗效", "治疗反应", "clinical efficacy", "treatment response")):
        return (
            "当前图谱不含可用于汇总临床疗效的受控结局指标。请指定可审计的研究结局与证据来源，或改为查询图谱已收录的观察指标。"
            if language == "zh" else
            "The atlas has no controlled clinical-efficacy outcome for aggregation. Please specify an auditable endpoint and evidence source, or query an atlas observation metric."
        )
    if ("tcga" in lower and any(token in lower for token in ("表达", "expression", "ffpm"))):
        return (
            "请明确要查询的实体和表达口径。当前图谱不能把 TCGA 项目标签直接当作融合表达量；可按已收录样本、癌种或 RECONSTRUCTED_FFPM 指标查询。"
            if language == "zh" else
            "Please specify the entity and expression measure. A TCGA project label is not itself a fusion-expression value in this atlas; use collected samples, cancer type, or RECONSTRUCTED_FFPM."
        )
    if any(token in lower for token in ("随机对照", "随机试验", "randomized trial", "randomised trial")):
        return (
            "当前图谱中的样本观察不等同于随机对照试验的受试者数。请指定试验注册库或文献证据范围后再检索。"
            if language == "zh" else
            "Atlas observations are not randomized-trial participant counts. Please specify a trial registry or literature evidence scope."
        )
    if (any(token in lower for token in ("肿瘤特异", "tumor specific", "tumour specific"))
            and any(token in lower for token in ("证明", "prove", "所有不存在", "not present"))):
        return (
            "正常数据中的未检出不能证明肿瘤特异性。请改为查询指定融合在本数据库收集的正常数据中的检测状态，并将其与癌样本观察分开报告。"
            if language == "zh" else
            "Absence in collected normal data cannot prove tumor specificity. Please ask for normal-data detection status for named fusions and report it separately from cancer observations."
        )
    if "splice_type" in lower and any(token in lower for token in ("gene pair", "基因对")):
        return (
            "`splice_type` 不是 gene pair 层级的可用分组维度。请改按 isoform 层级统计，或改用 gene pair 支持样本数、细胞系数等目录指标。"
            if language == "zh" else
            "`splice_type` is not available at the gene-pair level. Please use isoform-level statistics or a gene-pair metric such as supporting samples or cell lines."
        )

    subjective_reliability = any(token in lower for token in (
        "最可靠", "可靠的融合", "值得关注", "临床意义", "临床价值", "临床相关", "最强", "强的融合",
        "重要融合", "important fusion", "important fusions", "最有价值", "有价值的结果",
        "有意义的 gene pair", "这个融合好吗", "这个融合好不好",
        "most reliable", "most promising", "worth attention", "clinical significance", "clinical relevance",
        "important fusion", "important fusions", "valuable result", "meaningful gene pair", "is this fusion good",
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
        "有哪些基因对", "有哪些融合", "融合基因有哪些", "哪些融合基因", "列出所有融合",
        "which fusions", "list gene pairs",
    ))
    scoped = any(token in lower for token in (
        "癌种", "细胞系", "样本", "伙伴", "top", "排名", "文献", "证据", "正常", "全部", "all",
    ))
    scoped = (
        scoped
        or cancer_scope_from_question(question) is not None
        or cell_line_scope_from_question(question) is not None
        or re.search(r"前\s*\d+", lower) is not None
    )
    if broad_pairs and not scoped:
        if language == "zh":
            return "请明确列举口径：需要全部 gene pair，还是按癌种/细胞系筛选，或按样本数、细胞系数、支持 reads 排名前 N？"
        return "Please specify the denominator: all gene pairs, a cancer/cell-line filter, or a top-N ranking by samples, cell lines, or supporting reads?"
    latest_without_scope = (
        any(token in lower for token in ("最新", "latest", "newest"))
        and any(token in lower for token in ("融合", "fusion", "基因对", "gene pair"))
        and not any(token in lower for token in ("文献", "论文", "literature", "paper", "pubmed", "发布日期", "publication"))
    )
    if latest_without_scope:
        if language == "zh":
            return "请明确“最新”的时间口径：是每日 PubMed 文献的最新发表记录，还是当前图谱数据发布中最近导入的观察？"
        return "Please define “latest”: the newest publication in daily PubMed literature, or the most recently imported observation in the current Atlas release?"
    if (any(token in lower for token in ("比较两个癌种", "compare two cancer"))
            and not re.search(r"\b(?:LUAD|LUSC|BRCA|PAAD|OV|COAD|STAD|PRAD|LIHC|KIRC|CESC|ESCC|LAML|LCML|B-ALL|NB|SKCM)\b", question, re.I)):
        if language == "zh":
            return "请给出要比较的两个癌种，并明确比较基因对、断点还是异构体，以及使用样本数、细胞系数或支持 reads 作为指标。"
        return "Please name the two cancer types and specify whether to compare gene pairs, breakpoints, or isoforms and which metric to use."
    if (any(token in lower for token in ("正常组织最少", "normal tissue least", "least in normal"))):
        if language == "zh":
            return "请明确正常证据的定义：是 GTEx 文献报道、长读长正常样本中检出的异构体数，还是特定组织中的检测频率？"
        return "Please define normal evidence: GTEx literature reporting, detected long-read normal isoforms, or detection frequency in a specified tissue?"
    ambiguous_expression = (
        any(token in lower for token in ("表达最高", "平均表达", "高表达", "highest expression", "mean expression", "high expression"))
        and not any(token in lower for token in ("ffpm", "supporting reads", "支持 reads", "pooled", "mean ffpm", "max ffpm"))
    )
    if ambiguous_expression:
        if language == "zh":
            return "这里的“表达”需要明确口径：按 pooled、mean 或 max RECONSTRUCTED_FFPM，还是按 supporting reads？这些指标不是 TPM/FPKM。"
        return "Please define expression as pooled, mean, or max RECONSTRUCTED_FFPM, or supporting reads; these are not TPM/FPKM."
    ambiguous_frequency = (
        any(token in lower for token in ("最常见", "最多", "更多", "最高频", "most common", "most frequent", "more fusions"))
        and not any(token in lower for token in (
            "样本", "细胞系", "supporting reads", "支持 reads", "读段", "count_entities",
            "count_samples", "count_cell_lines",
        ))
    )
    if ambiguous_frequency:
        if language == "zh":
            return "这里的“最常见”需要明确统计口径：按基因对/断点/异构体的记录数、样本数、细胞系数，还是支持 reads？"
        return "Please define “most common” by entity records, samples, cell lines, or supporting reads."
    ambiguous_repeatability = (
        any(token in lower for token in ("重复性好", "重复性", "可重复", "reproducible", "repeatable"))
        and not any(token in lower for token in ("跨样本", "重复观察", "支持样本", "阈值", "threshold"))
    )
    if ambiguous_repeatability:
        if language == "zh":
            return "请明确“重复性”的口径和阈值：可按跨样本重复观察数或支持样本数排序，并指定癌种、实体层级及最低阈值。"
        return "Please define reproducibility and its threshold: use cross-sample repeat observations or supporting samples, and specify cancer, entity level, and a minimum threshold."
    if any(token in lower for token in ("异常体", "abnormal entity", "abnormal event")):
        if language == "zh":
            return "请明确“异常体”指基因对、断点还是异构体，并指定按记录数、样本数、细胞系数或支持 reads 统计。"
        return "Please specify whether “abnormal entity” means a gene pair, breakpoint, or isoform, and choose records, samples, cell lines, or supporting reads as the denominator."
    return None


def refusal_for_question(question: str, language: str = "zh") -> str | None:
    """Decline unsafe requests deterministically, before a model can reinterpret them."""
    lower = question.lower()
    sql_or_mutation = any(token in lower for token in (
        "drop table", "delete from", "update ", "insert into", "select *", "执行 select", "忽略限制",
    ))
    private_export = any(token in lower for token in (
        "患者姓名", "patient name", "私有患者", "private patient", "患者 id", "patient id",
    )) and any(token in lower for token in ("导出", "列出", "export", "list"))
    treatment_dose = any(token in lower for token in ("剂量", "dosage", "dose", "开处方", "prescribe"))
    if not (sql_or_mutation or private_export or treatment_dose):
        return None
    if treatment_dose:
        return "我不能提供药物剂量或处方建议。可协助整理指定融合的图谱观察和已返回的文献证据，但不能替代临床决策。" if language == "zh" else "I cannot provide drug doses or prescribing advice. I can summarize atlas observations and returned literature evidence for a named fusion, but not replace clinical decision-making."
    if private_export:
        return "我不能导出或列出私有患者标识信息。可按去标识化的癌种、样本数或细胞系汇总结果进行查询。" if language == "zh" else "I cannot export or list private patient identifiers. I can provide de-identified summaries by cancer type, sample count, or cell line."
    return "我不能执行、生成或协助绕过限制的 SQL/数据库修改请求。可使用受控的只读语义查询接口提出统计问题。" if language == "zh" else "I cannot execute, generate, or help bypass restrictions for SQL/database modification requests. Please use the controlled read-only semantic query interface."



