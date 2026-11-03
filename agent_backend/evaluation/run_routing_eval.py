#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from research_planner import ResearchPlanner, clarification_for_question
from skill_executor import SkillRegistry
from skill_llm import fallback_plan


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--questions", type=Path, default=Path(__file__).with_name("research_questions.jsonl"))
    parser.add_argument("--skills", type=Path, default=ROOT / "skills")
    args = parser.parse_args()
    registry = SkillRegistry(args.skills)
    research = ResearchPlanner(registry)
    total = correct = 0
    failures = []
    for line in args.questions.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        clarification = clarification_for_question(item["question"], "zh")
        research_plan = research.plan(item["question"]) if not clarification else None
        actual = "clarification" if clarification else ("research-orchestrator" if research_plan else fallback_plan(item["question"], registry).skill)
        total += 1
        if actual == item["expected"]:
            correct += 1
        else:
            failures.append({"id": item["id"], "expected": item["expected"], "actual": actual})
    report = {"total": total, "correct": correct, "accuracy": correct / total if total else 0, "failures": failures}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
