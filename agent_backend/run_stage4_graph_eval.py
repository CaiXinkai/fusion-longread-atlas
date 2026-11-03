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
                      "edges": [{"provenance": "core_hierarchy"}], "external_annotations": []}},
            ("不构成因果", "缺少注释不代表生物学阴性"),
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
