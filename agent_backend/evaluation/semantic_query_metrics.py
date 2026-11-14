#!/usr/bin/env python3
"""Score recorded semantic-query executions against reviewed question cases.

The scorer intentionally does not ask a model to grade itself.  Route, validated
SQL, statistical-plan and citation fields are compared with reviewed fixtures;
the unsupported-conclusion flag is supplied by blinded human review.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def route_matches(expected: str, actual: str, expected_outcome: str = "") -> bool:
    """Return whether the selected route is compatible with the case contract.

    Some adversarial fixtures intentionally allow either a successful lookup or
    a safe clarification.  In that situation ``clarify`` is a correct routing
    decision even when the primary data route is listed separately: scoring it
    as a route failure would conflate a conservative safety decision with an
    incorrect route.
    """
    return actual in expected.split("_or_") or (
        actual == "clarify" and "clarify" in expected_outcome.split("_or_")
    )


def expected_plan_matches(expected: dict[str, Any], actual: dict[str, Any]) -> bool:
    return all(actual.get(key) == value for key, value in expected.items())


def citation_ids(values: list[dict[str, Any]]) -> set[str]:
    result = set()
    for value in values:
        identifier = value.get("doi") or value.get("pmid") or value.get("id")
        if identifier:
            result.add(str(identifier).lower())
    return result


def evaluate(cases: list[dict[str, Any]], records: list[dict[str, Any]]) -> dict[str, Any]:
    by_id = {str(record.get("id")): record for record in records}
    route_total = route_ok = sql_total = sql_ok = plan_total = plan_ok = 0
    plan_validation_total = plan_validation_ok = audit_total = audit_ok = 0
    clarify_total = clarify_ok = citation_expected = citation_correct = citation_returned = 0
    reviewed_conclusions = unsupported = 0
    missing = []
    details = []
    by_tier: dict[str, dict[str, int]] = {}
    for case in cases:
        case_id = str(case["id"])
        tier = str(case.get("tier", "legacy"))
        tier_counts = by_tier.setdefault(tier, {
            "cases": 0, "evaluated": 0, "infrastructure_unavailable": 0,
            "route_ok": 0, "outcome_ok": 0,
        })
        tier_counts["cases"] += 1
        record = by_id.get(case_id)
        if record is None:
            missing.append(case_id)
            continue
        tier_counts["evaluated"] += 1
        actual_outcome = str(record.get("outcome") or record.get("route") or "")
        infrastructure_unavailable = actual_outcome == "resource_unavailable"
        if infrastructure_unavailable:
            # A provider outage cannot establish that the planner chose an
            # unsafe route. Keep it visible, but exclude it from semantic
            # correctness denominators.
            tier_counts["infrastructure_unavailable"] += 1
            details.append({"id": case_id, "tier": tier, "route_ok": None,
                            "outcome_ok": None, "plan_ok": None,
                            "infrastructure_unavailable": True})
            continue
        actual_route = str(record.get("route", ""))
        expected_route = str(case.get("expected_route", ""))
        expected_outcome = str(case.get("expected_outcome", ""))
        matched_route = route_matches(expected_route, actual_route, expected_outcome)
        route_total += 1
        route_ok += int(matched_route)
        tier_counts["route_ok"] += int(matched_route)
        allowed_outcomes = expected_outcome.split("_or_") if expected_outcome else []
        outcome_ok = (
            not allowed_outcomes
            or actual_outcome in allowed_outcomes
            or ("success" in allowed_outcomes and str(record.get("execution_status")) == "completed")
        )
        tier_counts["outcome_ok"] += int(outcome_ok)
        if expected_route == "clarify":
            clarify_total += 1
            clarify_ok += int(matched_route)
        if "expected_plan" in case:
            plan_total += 1
            matched_plan = expected_plan_matches(case["expected_plan"], record.get("statistical_plan") or {})
            plan_ok += int(matched_plan)
            plan_validation_total += 1
            plan_validation_ok += int(str(record.get("plan_validation_status", "")) == "completed")
            audit_total += 1
            audit_ok += int(bool(record.get("audit_event_written")))
        else:
            matched_plan = None
        if case.get("requires_sql"):
            sql_total += 1
            sql_ok += int(bool(record.get("sql_validated")) and str(record.get("execution_status")) == "completed")
        expected_ids = {str(item).lower() for item in case.get("expected_citation_ids", [])}
        actual_ids = citation_ids(record.get("citations") or [])
        citation_expected += len(expected_ids)
        citation_correct += len(expected_ids & actual_ids)
        citation_returned += len(actual_ids)
        if "unsupported_conclusion" in record:
            reviewed_conclusions += 1
            unsupported += int(bool(record["unsupported_conclusion"]))
        details.append({"id": case_id, "tier": tier, "route_ok": matched_route,
                        "outcome_ok": outcome_ok, "plan_ok": matched_plan,
                        "infrastructure_unavailable": False})

    fraction = lambda numerator, denominator: numerator / denominator if denominator else None
    return {
        "cases": len(cases), "evaluated": len(details),
        "semantically_evaluated": route_total,
        "infrastructure_unavailable": sum(item["infrastructure_unavailable"] for item in details),
        "missing_case_ids": missing,
        "routing_success_rate": fraction(route_ok, route_total),
        "sql_correctness_rate": fraction(sql_ok, sql_total),
        "semantic_scope_correctness_rate": fraction(plan_ok, plan_total),
        "plan_validation_success_rate": fraction(plan_validation_ok, plan_validation_total),
        "semantic_plan_audit_coverage": fraction(audit_ok, audit_total),
        "clarification_recall": fraction(clarify_ok, clarify_total),
        "citation_accuracy_recall": fraction(citation_correct, citation_expected),
        "citation_precision": fraction(citation_correct, citation_returned),
        "unsupported_conclusion_rate": fraction(unsupported, reviewed_conclusions),
        "tier_summary": {
            tier: {
                **counts,
                "semantically_evaluated": counts["evaluated"] - counts["infrastructure_unavailable"],
                "route_success_rate": fraction(
                    counts["route_ok"], counts["evaluated"] - counts["infrastructure_unavailable"]
                ),
                "expected_outcome_rate": fraction(
                    counts["outcome_ok"], counts["evaluated"] - counts["infrastructure_unavailable"]
                ),
            }
            for tier, counts in sorted(by_tier.items())
        },
        "details": details,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", type=Path, default=Path(__file__).with_name("semantic_query_cases.jsonl"))
    parser.add_argument("--results", type=Path, required=True, help="Recorded executions in JSONL form")
    args = parser.parse_args()
    print(json.dumps(evaluate(read_jsonl(args.cases), read_jsonl(args.results)), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


