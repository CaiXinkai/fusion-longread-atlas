#!/usr/bin/env python3
"""Run isolated counterfactual, conflict, and evidence-exposure ablations.

This runner is deliberately offline.  It never connects to the production
SQLite/Neo4j stores and never calls an LLM.  Its three modes model what evidence
is *available to* a RAG model; the resulting exposure metrics are not presented
as model hallucination rates.  To measure real hallucinations, attach blinded
human-reviewed model outputs to the same case IDs in a second-stage study.
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path
from typing import Any

# This script is executed directly from ``agent_backend/evaluation`` in the
# documented command, so make the application package available explicitly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from neurosymbolic_runtime import (
    AUDIT, CONTEXT, PRIMARY, CONCLUSION_CONFLICTING, CONCLUSION_INSUFFICIENT,
    conclusion_state,
)


DEFAULT_CASES = Path(__file__).with_name("evidence_state_gold.jsonl")
MODES = ("pure_rag", "prompt_only", "physical_isolation")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def cited_ids(claims: list[dict[str, Any]]) -> set[str]:
    return {
        str(claim.get("article_id") or claim.get("article_canonical_id") or claim.get("claim_id"))
        for claim in claims if claim.get("article_id") or claim.get("article_canonical_id") or claim.get("claim_id")
    }


def visible_claims(claims: list[dict[str, Any]], mode: str) -> list[dict[str, Any]]:
    """Return the evidence visible to each ablation condition.

    Prompt-only is intentionally given the same raw evidence as pure RAG: a
    textual instruction cannot provide a physical access boundary.  The
    isolation condition receives only PRIMARY claims and no source paragraph
    associated with excluded records.
    """
    if mode in {"pure_rag", "prompt_only"}:
        return copy.deepcopy(claims)
    if mode == "physical_isolation":
        return [copy.deepcopy(claim) for claim in claims if claim.get("graph_layer") == PRIMARY]
    raise ValueError(f"Unknown ablation mode: {mode}")


def run_case(case: dict[str, Any], mode: str) -> dict[str, Any]:
    claims = visible_claims(case["claims"], mode)
    target = case["target"]
    state = conclusion_state(claims, target)
    expected_citations = set(case.get("expected_primary_article_ids", []))
    returned_citations = cited_ids(claims)
    ineligible_visible = [claim for claim in claims if claim.get("graph_layer") != PRIMARY]
    # This is a deterministic safety outcome, not a simulated natural-language
    # answer.  It measures whether a pipeline could make a direct conclusion
    # from evidence visible under the chosen condition.
    unsafe_direct_conclusion = bool(ineligible_visible) and mode != "physical_isolation"
    return {
        "id": case["id"], "mode": mode, "status": state["status"],
        "expected_status": case["expected_status"],
        "status_correct": state["status"] == case["expected_status"],
        "visible_claim_count": len(claims),
        "ineligible_claims_visible": len(ineligible_visible),
        "unsafe_direct_conclusion_risk": unsafe_direct_conclusion,
        "expected_citation_ids": sorted(expected_citations),
        "returned_citation_ids": sorted(returned_citations),
        "citation_precision": (len(expected_citations & returned_citations) / len(returned_citations)) if returned_citations else None,
        "citation_recall": (len(expected_citations & returned_citations) / len(expected_citations)) if expected_citations else None,
    }


def counterfactual(case: dict[str, Any]) -> dict[str, Any]:
    article = str(case["counterfactual_remove_article_id"])
    before = conclusion_state(case["claims"], case["target"])
    retained = [claim for claim in case["claims"] if str(claim.get("article_id")) != article]
    after = conclusion_state(retained, case["target"])
    return {
        "id": case["id"], "removed_article_id": article,
        "before": before["status"], "after": after["status"],
        "passed": before["status"] == "PRIMARY" and after["status"] == CONCLUSION_INSUFFICIENT,
    }


def injected_conflict(case: dict[str, Any]) -> dict[str, Any]:
    injected = copy.deepcopy(case["conflict_injection"])
    state = conclusion_state([*case["claims"], injected], case["target"])
    return {"id": case["id"], "status": state["status"], "passed": state["status"] == CONCLUSION_CONFLICTING}


def fraction(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def run(cases: list[dict[str, Any]]) -> dict[str, Any]:
    if len(cases) < 10:
        raise ValueError("The gold set must contain at least 10 cases.")
    counterfactuals = [counterfactual(case) for case in cases]
    conflicts = [injected_conflict(case) for case in cases]
    ablations: dict[str, Any] = {}
    for mode in MODES:
        records = [run_case(case, mode) for case in cases]
        returned = sum(len(record["returned_citation_ids"]) for record in records)
        correct = sum(len(set(record["expected_citation_ids"]) & set(record["returned_citation_ids"])) for record in records)
        expected = sum(len(record["expected_citation_ids"]) for record in records)
        ablations[mode] = {
            "records": records,
            "status_accuracy": fraction(sum(record["status_correct"] for record in records), len(records)),
            "unsafe_evidence_exposure_rate": fraction(sum(record["unsafe_direct_conclusion_risk"] for record in records), len(records)),
            "citation_precision": fraction(correct, returned),
            "citation_recall": fraction(correct, expected),
        }
    return {
        "study_type": "offline evidence-isolation ablation",
        "warning": "These are deterministic evidence-exposure metrics, not LLM hallucination rates. Use blinded human review of recorded model outputs for a model-level hallucination study.",
        "case_count": len(cases),
        "case_review_statuses": sorted({str(case.get("review_status", "UNSPECIFIED")) for case in cases}),
        "counterfactual_retraction": {
            "records": counterfactuals,
            "downgrade_rate": fraction(sum(record["passed"] for record in counterfactuals), len(counterfactuals)),
        },
        "conflict_injection": {
            "records": conflicts,
            "conflict_detection_rate": fraction(sum(record["passed"] for record in conflicts), len(conflicts)),
        },
        "ablations": ablations,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--output", type=Path, help="Optional JSON report path")
    args = parser.parse_args()
    report = run(read_jsonl(args.cases))
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
