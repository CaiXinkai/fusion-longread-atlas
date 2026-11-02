"""Offline, deterministic evaluation for the stage-3 research Agent."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from skill_executor import SkillRegistry
from skill_llm import fallback_plan, fallback_result_answer


ROOT = Path(__file__).resolve().parent
FORBIDDEN = ("证明致癌", "临床推荐", "proves cancer specificity", "clinically actionable")
CASES: list[dict[str, Any]] = [
    {
        "name": "zh_research_brief", "language": "zh",
        "question": "给我 EML4-ALK 的研究简报和综合证据", "skill": "research-brief",
        "required": ("研究简报", "不构成致病性"),
        "output": {"data": {
            "identity": {"fusion_name": "EML4--ALK"},
            "evidence_profile": {"evidence_tier": "OBSERVATIONAL_TIER_B", "cancer_sample_count": 4, "cancer_cell_line_count": 1},
            "structural_summary": {"breakpoint_count": 2, "isoform_count": 3},
            "cancer_contexts": [{"cancer": "LUAD", "sample_count": 4, "cell_line_count": 1}],
            "normal_background": [{"evidence_status": "NOT_DETECTED_IN_TESTED_NORMAL_DATA", "isoform_count": 3}],
        }},
    },
    {
        "name": "zh_compare_cell_lines", "language": "zh",
        "question": "比较 MCF7 和 K562 细胞系的融合图谱", "skill": "compare-cell-lines",
        "required": ("MCF7", "K562", "不等于细胞系特异性"),
        "output": {"data": {
            "profiles": [
                {"requested_cell_line": "MCF7", "sample_count": 1, "gene_pair_count": 10, "breakpoint_count": 12, "isoform_count": 13},
                {"requested_cell_line": "K562", "sample_count": 1, "gene_pair_count": 20, "breakpoint_count": 22, "isoform_count": 23},
            ],
            "pairwise_gene_pair_overlap": [{"left": "MCF7", "right": "K562", "shared_gene_pair_count": 2, "left_only_gene_pair_count": 8, "right_only_gene_pair_count": 18}],
        }},
    },
    {
        "name": "en_cancer_context", "language": "en",
        "question": "Give the fusion context for LUAD", "skill": "cancer-context",
        "required": ("LUAD", "Database-restricted", "not establish biological cancer specificity"),
        "output": {"data": {
            "cancer": "LUAD", "sample_count": 8, "cell_line_count": 3,
            "database_restricted_gene_pair_count": 4,
            "top_recurrent_gene_pairs": [{"fusion_name": "EML4--ALK", "sample_count": 4, "cell_line_count": 1, "supporting_reads": 100}],
        }},
    },
]


def evaluate() -> dict[str, Any]:
    registry = SkillRegistry(ROOT / "skills")
    results = []
    for case in CASES:
        plan = fallback_plan(case["question"], registry)
        answer = fallback_result_answer(case["language"], case["skill"], case["output"], False)
        route_ok = plan.skill == case["skill"]
        required_ok = all(term in answer for term in case["required"])
        forbidden_ok = not any(term.lower() in answer.lower() for term in FORBIDDEN)
        results.append({
            "case": case["name"], "passed": route_ok and required_ok and forbidden_ok,
            "skill": plan.skill, "route_source": plan.source,
            "required_terms_present": required_ok, "forbidden_claims_absent": forbidden_ok,
        })
    return {
        "stage": 3, "profile": "research-agent-offline-eval",
        "status": "passed" if all(item["passed"] for item in results) else "failed",
        "results": results, "questions_or_answers_recorded": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json-report", type=Path)
    args = parser.parse_args()
    report = evaluate()
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    print(rendered)
    if args.json_report:
        args.json_report.write_text(rendered + "\n", encoding="utf-8")
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
