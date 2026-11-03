"""Offline boundary evaluation for stage-4 graph and annotation Skills."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from skill_executor import SkillRegistry
from skill_llm import fallback_plan, fallback_result_answer


ROOT = Path(__file__).resolve().parent


def evaluate() -> dict:
    registry = SkillRegistry(ROOT / "skills")
    cases = [
        (
            "zh_graph", "zh", "查看 EML4-ALK 的证据图谱关系", "graph-neighborhood",
            {"data": {"node": {"node_id": "EML4|ALK", "label": "EML4--ALK"},
                      "nodes": [
                          {"node_type": "gene_pair", "node_id": "EML4|ALK", "label": "EML4--ALK"},
                          {"node_type": "breakpoint", "node_id": "bp-1", "label": "EML4--ALK"},
                      ],
                      "edges": [{
                          "source_type": "gene_pair", "source_id": "EML4|ALK",
                          "edge_type": "HAS_BREAKPOINT", "target_type": "breakpoint",
                          "target_id": "bp-1", "provenance": "core_hierarchy",
                      }],
                      "external_annotations": [],
                      "neighborhood_annotations": [{
                          "entity_type": "breakpoint", "entity_id": "bp-1",
                          "annotation_type": "curated_record", "annotation_value": "record-1",
                          "source_name": "reviewed-source", "source_version": "2026-01",
                          "evidence_level": "CURATED",
                      }],
                      "evidence_summary": {"cancer_sample_count": 2, "cancer_cell_line_count": 2,
                                           "cancer_type_count": 1},
                      "structural_summary": {"breakpoint_count": 1, "isoform_count": 2},
                      "normal_background": [{"evidence_status": "NOT_DETECTED", "isoform_count": 2}],
                      "annotation_scope": {"status": "NEIGHBORHOOD_ANNOTATED",
                                           "direct_annotation_count": 0,
                                           "database_annotation_count": 1},
                      "query_scope": {"max_depth": 2}}},
            ("HAS_BREAKPOINT", "bp-1", "NEIGHBORHOOD_ANNOTATED", "不构成因果", "不代表生物学阴性"),
        ),
        (
            "en_annotation_coverage", "en", "Are domain predictions imported?", "annotation-coverage",
            {"data": {"source_count": 0, "annotation_count": 0, "domain_prediction_status": "NOT_IMPORTED"}},
            ("NOT_IMPORTED", "zero coverage is not biological absence"),
        ),
    ]
    results = []
    for name, language, question, expected, output, terms in cases:
        plan = fallback_plan(question, registry)
        answer = fallback_result_answer(language, expected, output, False)
        passed = plan.skill == expected and all(term.lower() in answer.lower() for term in terms)
        results.append({"case": name, "passed": passed, "skill": plan.skill, "route_source": plan.source})
    return {
        "stage": 4, "profile": "evidence-graph-offline-eval",
        "status": "passed" if all(row["passed"] for row in results) else "failed",
        "results": results, "questions_or_answers_recorded": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json-report", type=Path)
    args = parser.parse_args()
    report = evaluate()
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    print(text, end="")
    if args.json_report:
        args.json_report.write_text(text, encoding="utf-8")
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
