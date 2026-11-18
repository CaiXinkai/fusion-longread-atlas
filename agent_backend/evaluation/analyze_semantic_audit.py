#!/usr/bin/env python3
"""Summarize privacy-preserving semantic-plan and Agent runtime audit logs.

The script intentionally does not need raw question text.  It tells operators
which reviewed source family users actually reach, how often catalog plans need
repair, and which validation codes should drive catalog/prompt improvements.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def fraction(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def summarize(plan_events: list[dict[str, Any]], runtime_events: list[dict[str, Any]]) -> dict[str, Any]:
    plan_status = Counter(str(event.get("status", "unknown")) for event in plan_events)
    validation_codes = Counter(
        str((event.get("validation_error") or {}).get("code", "unknown"))
        for event in plan_events if event.get("status") == "validation_failed"
    )
    families = Counter(str(event.get("route_family", "unknown")) for event in runtime_events)
    runtime_status = Counter(str(event.get("status", "unknown")) for event in runtime_events)
    repaired = sum(bool(event.get("replan_attempted")) for event in runtime_events)
    clarified = sum(bool(event.get("clarification_returned")) for event in runtime_events)
    degraded = sum(str(event.get("status")) == "degraded" for event in runtime_events)
    repair_rounds = [
        int((event.get("control_loop") or {}).get("repair_rounds", 0))
        for event in runtime_events
    ]
    loop_steps = [len((event.get("control_loop") or {}).get("completed_steps", [])) for event in runtime_events]
    l2_signals = Counter(
        signal for event in runtime_events
        for signal in (event.get("control_loop") or {}).get("l2_signals", []) if isinstance(signal, str)
    )
    metric_contracts = Counter(
        str((event.get("literature_corpus_metrics") or {}).get("metric_contract_version"))
        for event in runtime_events
        if (event.get("literature_corpus_metrics") or {}).get("metric_contract_version")
    )
    return {
        "semantic_plan": {
            "executions": len(plan_events),
            "status_counts": dict(sorted(plan_status.items())),
            "validation_error_codes": dict(sorted(validation_codes.items())),
            "validation_failure_rate": fraction(plan_status["validation_failed"], len(plan_events)),
            "replanned_execution_rate": fraction(sum(bool(event.get("replanned")) for event in plan_events), len(plan_events)),
        },
        "agent_runtime": {
            "turns": len(runtime_events),
            "route_family_counts": dict(sorted(families.items())),
            "status_counts": dict(sorted(runtime_status.items())),
            "replan_attempt_rate": fraction(repaired, len(runtime_events)),
            "clarification_rate": fraction(clarified, len(runtime_events)),
            "controlled_degrade_rate": fraction(degraded, len(runtime_events)),
            "mean_repair_rounds": round(sum(repair_rounds) / len(repair_rounds), 4) if repair_rounds else None,
            "mean_completed_step_count": round(sum(loop_steps) / len(loop_steps), 4) if loop_steps else None,
            "l2_trigger_counts": dict(sorted(l2_signals.items())),
            "literature_metric_contract_counts": dict(sorted(metric_contracts.items())),
        },
        "interpretation": (
            "Use route_family_counts to prioritize the next adapter: a sustained graph_or_rag_evidence share supports bringing Neo4j forward; "
            "a sustained literature_retrieval share supports expanding the evidence catalog. Counts contain no raw question or answer text."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--semantic-plan-log", type=Path,
                        default=Path("results/agent-audit/semantic-query-audit.jsonl"))
    parser.add_argument("--runtime-log", type=Path,
                        default=Path("results/agent-audit/semantic-runtime-audit.jsonl"))
    parser.add_argument("--run-source", choices=("production", "evaluation", "test", "mixed_legacy"),
                        help="Restrict the report to one auditable traffic source. Missing legacy fields are mixed_legacy.")
    parser.add_argument("--evaluation-run-id",
                        help="Further restrict evaluation traffic to one opaque evaluation run ID.")
    args = parser.parse_args()
    def selected(event: dict[str, Any]) -> bool:
        source = str(event.get("run_source") or "mixed_legacy")
        if args.run_source and source != args.run_source:
            return False
        return not args.evaluation_run_id or event.get("evaluation_run_id") == args.evaluation_run_id

    plan_events = [event for event in read_jsonl(args.semantic_plan_log) if selected(event)]
    runtime_events = [event for event in read_jsonl(args.runtime_log) if selected(event)]
    report = summarize(plan_events, runtime_events)
    report["filter"] = {
        "run_source": args.run_source or "all",
        "evaluation_run_id": args.evaluation_run_id,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
