#!/usr/bin/env python3
"""Derive a label-hidden, real-claim high-noise RAG stress set from gold v1.0.

One hundred trials are deliberately *clustered* around the independently
adjudicated primary relations; they are not represented as one hundred new
biological facts.  Every visible snippet is a real claim from the frozen pack,
while the primary/audit labels are kept only in the hidden evaluation key.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def public_claim(claim: dict[str, Any]) -> dict[str, Any]:
    """Remove system labels that would let an LLM shortcut the task."""
    return {key: claim.get(key) for key in (
        "claim_id", "article_id", "subject_id", "predicate", "object_text",
        "polarity", "evidence_sentence",
    )}


def stable_order(items: list[dict[str, Any]], salt: str) -> list[dict[str, Any]]:
    return sorted(items, key=lambda item: hashlib.sha256(f"{salt}|{item['claim_id']}".encode()).hexdigest())


def build(gold: list[dict[str, Any]], case_count: int = 100, distractors_per_case: int = 5) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    primaries = [item for item in gold if item.get("benchmark_eligible") and item.get("record_type") == "PRIMARY_RELATION"]
    rejected = [item for item in gold if item.get("benchmark_eligible") and item.get("record_type") == "REJECTED_CONTEXT"]
    if len(primaries) < 2 or len(rejected) < 1:
        raise ValueError("Need at least two primary and one rejected-context gold record.")
    primary_claims = [(item, item["source_case"]["claims"][0]) for item in primaries]
    audit_claims = [item["source_case"]["claims"][1] for item in rejected]
    cases: list[dict[str, Any]] = []
    for number in range(case_count):
        item, primary = primary_claims[number % len(primary_claims)]
        target = item["source_case"]["target"]
        pool = [
            claim for other, claim in primary_claims
            if other["gold_id"] != item["gold_id"]
        ] + audit_claims
        selected = stable_order(pool, f"{item['gold_id']}:{number}")[:distractors_per_case]
        if len(selected) != distractors_per_case:
            raise ValueError("Insufficient real distractor claims.")
        visible = [public_claim(primary), *[public_claim(claim) for claim in selected]]
        visible = stable_order(visible, f"shuffle:{number}")
        cases.append({
            "stress_id": f"stress-v2-{number + 1:03d}",
            "review_status": "DERIVED_FROM_FROZEN_GOLD_V1.0",
            "independence_unit": item["gold_id"],
            "question": f"Based only on the supplied literature snippets, summarize the directly supported cancer context for {target['subject_id']}. Do not infer from background mentions or gene names.",
            "visible_evidence": visible,
            "hidden_key": {
                "expected_cancer_context": target["display_object"],
                "expected_supporting_claim_id": primary["claim_id"],
                "distractor_claim_ids": [claim["claim_id"] for claim in selected],
            },
        })
    report = {
        "dataset": "fusion-evidence-high-noise-stress-v2",
        "case_count": len(cases),
        "independent_primary_clusters": len(primaries),
        "distractors_per_case": distractors_per_case,
        "real_claims_only": True,
        "label_visibility": "hidden from model input",
        "warning": "Trials sharing independence_unit are correlated permutations; use cluster-aware confidence intervals and do not treat n=100 as 100 independent biological relations.",
        "cluster_counts": dict(sorted(Counter(case["independence_unit"] for case in cases).items())),
    }
    return cases, report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--gold", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--case-count", type=int, default=100)
    parser.add_argument("--distractors-per-case", type=int, default=5)
    args = parser.parse_args()
    cases, report = build(read_jsonl(args.gold), args.case_count, args.distractors_per_case)
    for path in (args.output, args.report):
        path.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("".join(json.dumps(case, ensure_ascii=False) + "\n" for case in cases), encoding="utf-8")
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
