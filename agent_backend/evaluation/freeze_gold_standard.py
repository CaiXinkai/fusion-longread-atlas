#!/usr/bin/env python3
"""Freeze adjudicated real-evidence records into a versioned benchmark pack."""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


PRIMARY_DECISIONS = {"ACCEPT_PRIMARY", "ACCEPT_PRIMARY_WITH_CAVEAT"}
REJECT_DECISIONS = {"CONFIRM_REJECT", "OVERRIDE_TO_PRIMARY"}


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def parse_decisions(text: str) -> dict[str, tuple[str, str]]:
    decisions: dict[str, tuple[str, str]] = {}
    pattern = re.compile(r"^\s*([PR]\d{2})\s*=\s*([A-Z_]+)(?:\s*;\s*(.*))?\s*$")
    for raw in text.splitlines():
        match = pattern.match(raw)
        if not match:
            continue
        item, decision, note = match.groups()
        if item in decisions:
            raise ValueError(f"Duplicate decision for {item}")
        decisions[item] = (decision, (note or "").strip())
    return decisions


def build_gold(
    primary: list[dict[str, Any]],
    contrast: list[dict[str, Any]],
    decisions: dict[str, tuple[str, str]],
    quarantined_primary_items: set[str],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    output: list[dict[str, Any]] = []
    unresolved: list[str] = []
    for index, case in enumerate(sorted(primary, key=lambda item: item["id"]), start=1):
        item = f"P{index:02d}"
        decision, note = decisions.get(item, ("", ""))
        if decision not in PRIMARY_DECISIONS:
            unresolved.append(item)
            continue
        caveat = decision == "ACCEPT_PRIMARY_WITH_CAVEAT"
        benchmark_eligible = item not in quarantined_primary_items
        output.append({
            "gold_id": item,
            "record_type": "PRIMARY_RELATION",
            "gold_label": "PRIMARY",
            "benchmark_eligible": benchmark_eligible,
            "adjudication": {"decision": decision, "note": note, "caveat": caveat},
            "source_case": case,
        })
    for index, case in enumerate(sorted(contrast, key=lambda item: item["id"]), start=1):
        item = f"R{index:02d}"
        decision, note = decisions.get(item, ("", ""))
        if decision not in REJECT_DECISIONS:
            unresolved.append(item)
            continue
        if decision == "OVERRIDE_TO_PRIMARY":
            label, eligible = "PRIMARY", False
        else:
            label, eligible = "REJECTED_CONTEXT", True
        output.append({
            "gold_id": item,
            "record_type": "REJECTED_CONTEXT",
            "gold_label": label,
            "benchmark_eligible": eligible,
            "adjudication": {"decision": decision, "note": note, "caveat": False},
            "source_case": case,
        })
    expected = {f"P{n:02d}" for n in range(1, 11)} | {f"R{n:02d}" for n in range(1, 11)}
    missing = sorted(expected - set(decisions))
    if missing:
        raise ValueError(f"Missing human adjudication for: {', '.join(missing)}")
    if unresolved:
        raise ValueError(f"Non-accepting decision requires separate adjudication: {', '.join(unresolved)}")
    report = {
        "schema_version": "fusion-evidence-gold-v1.0",
        "frozen_at": datetime.now(UTC).isoformat(),
        "total_records": len(output),
        "benchmark_eligible_records": sum(item["benchmark_eligible"] for item in output),
        "labels": dict(sorted(Counter(item["gold_label"] for item in output).items())),
        "quarantined_items": sorted(item["gold_id"] for item in output if not item["benchmark_eligible"]),
        "caveated_items": sorted(item["gold_id"] for item in output if item["adjudication"]["caveat"]),
        "policy": {
            "primary_with_caveat": "Retained when the quoted PMID sentence directly supports the relation; caveat is disclosed.",
            "reference_mismatch": "Stored but excluded from benchmark scoring until the cited PMID/title/sentence is repaired.",
            "rejected_context": "Used only in audit/adversarial evaluation and never written to the production factual graph.",
        },
    }
    return output, report


def data_card(report: dict[str, Any]) -> str:
    return "\n".join([
        "# Fusion evidence gold v1.0 data card", "",
        f"- Frozen at: `{report['frozen_at']}`",
        f"- Records: {report['total_records']}; benchmark eligible: {report['benchmark_eligible_records']}",
        f"- Labels: `{json.dumps(report['labels'], ensure_ascii=False)}`",
        f"- Caveated items: `{', '.join(report['caveated_items']) or 'none'}`",
        f"- Quarantined items: `{', '.join(report['quarantined_items']) or 'none'}`",
        "",
        "## Scope", "",
        "This is an adjudicated relation-extraction and evidence-isolation benchmark, not a clinical guideline. "
        "Rejected contexts are retained as adversarial audit data and are not production facts.",
        "",
        "## Frozen policy", "",
        "- Directly supported primary relations are benchmark eligible unless their source metadata is explicitly quarantined.",
        "- PMID/title/sentence mismatches remain recorded but are excluded from scoring until repaired.",
        "- Any future edit creates a new version; v1.0 is immutable.",
        "",
    ])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--primary", type=Path, required=True)
    parser.add_argument("--contrast", type=Path, required=True)
    parser.add_argument("--decisions", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--data-card", type=Path, required=True)
    parser.add_argument("--quarantine-primary", action="append", default=[])
    args = parser.parse_args()
    records, report = build_gold(
        read_jsonl(args.primary), read_jsonl(args.contrast),
        parse_decisions(args.decisions.read_text(encoding="utf-8")), set(args.quarantine_primary),
    )
    for path in (args.output, args.report, args.data_card):
        path.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in records), encoding="utf-8")
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    args.data_card.write_text(data_card(report), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
