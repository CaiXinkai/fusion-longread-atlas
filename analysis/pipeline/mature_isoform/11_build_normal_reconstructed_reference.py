#!/usr/bin/env python3
"""Match normal read-supported RNA structures to cancer structures for the site.

An exact match requires directed gene pair, both projected genomic fusion
breakpoints, and the internal genomic block boundaries on both partners.
Outer RNA termini are intentionally not part of the structure key.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
from collections import Counter, defaultdict
from pathlib import Path


def blocks_from_audit(value: str) -> list[dict]:
    blocks = []
    for item in filter(None, value.split(";")):
        chromosome, interval, strand = item.rsplit(":", 2)
        start, end = map(int, interval.split("-"))
        blocks.append({"chromosome": chromosome, "start": start, "end": end, "strand": strand})
    return blocks


def chain_key(blocks: list[dict]) -> str:
    parts = []
    for index, block in enumerate(blocks):
        first, last = index == 0, index == len(blocks) - 1
        plus = block["strand"] == "+"
        start = "terminal" if (first and plus) or (last and not plus) else block["start"]
        end = "terminal" if (first and not plus) or (last and plus) else block["end"]
        parts.append(f"{start}-{end}:{block['strand']}")
    return "|".join(parts)


def structure_key(left_bp: str, right_bp: str, left_blocks: list[dict], right_blocks: list[dict]) -> str:
    return f"{left_bp}|{right_bp}|{chain_key(left_blocks)}//{chain_key(right_blocks)}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--normal-audit", type=Path, required=True)
    parser.add_argument("--cancer-details", type=Path, required=True)
    parser.add_argument("--normal-sample-metadata", type=Path,
                        help="Statistics JSON with normal sample IDs and tissue labels")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    sample_tissues = {}
    if args.normal_sample_metadata:
        metadata = json.loads(args.normal_sample_metadata.read_text(encoding="utf-8"))
        sample_tissues = {row["id"]: row.get("cellLine", "") for row in metadata["samples"]
                          if row.get("cohort") == "Normal"}

    normal = defaultdict(lambda: {"samples": set(), "reads": 0, "calls": 0,
                                  "classes": Counter(), "per_sample": defaultdict(lambda: {"reads": 0, "calls": 0})})
    status = Counter()
    with gzip.open(args.normal_audit, "rt", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            status[row["status"]] += 1
            if row["status"] != "PASS":
                continue
            pair = f"{row['left_gene']}|{row['right_gene']}"
            key = structure_key(row["projected_left_breakpoint"], row["projected_right_breakpoint"],
                                blocks_from_audit(row["left_blocks"]), blocks_from_audit(row["right_blocks"]))
            item = normal[(pair, key)]
            item["samples"].add(row["sample_id"])
            reads = int(row["modal_chain_support_reads"] or 0)
            item["reads"] += reads
            item["calls"] += 1
            item["classes"][row["sequence_class"]] += 1
            item["per_sample"][row["sample_id"]]["reads"] += reads
            item["per_sample"][row["sample_id"]]["calls"] += 1

    matches = defaultdict(dict)
    cancer_calls = 0
    for path in sorted(args.cancer_details.glob("*.json")):
        for pair, records in json.loads(path.read_text(encoding="utf-8")).items():
            for row in records:
                cancer_calls += 1
                key = structure_key(row["projectedLeftBreakpoint"], row["projectedRightBreakpoint"],
                                    row["leftBlocks"], row["rightBlocks"])
                item = normal.get((pair, key))
                if item is None:
                    continue
                matches[pair][key] = {
                    "normalSamples": sorted(item["samples"]),
                    "normalSampleCount": len(item["samples"]),
                    "normalSampleDetails": [
                        {"sampleId": sample, "tissue": sample_tissues.get(sample, ""),
                         "modalChainSupportReads": item["per_sample"][sample]["reads"],
                         "reconstructedCalls": item["per_sample"][sample]["calls"]}
                        for sample in sorted(item["samples"])
                    ],
                    "normalCalls": item["calls"],
                    "normalModalChainReads": item["reads"],
                    "normalSequenceClasses": dict(item["classes"]),
                }

    output = {pair: structures for pair, structures in sorted(matches.items())}
    (args.output_dir / "normal_structure_matches.json").write_text(
        json.dumps(output, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    summary = {
        "normal_calls": sum(status.values()), "normal_sequence_calls": status["PASS"],
        "normal_failed_calls": status["FAILED"], "normal_structures": len(normal),
        "cancer_sequence_calls_checked": cancer_calls,
        "matched_cancer_gene_pairs": len(matches),
        "matched_cancer_structures": sum(map(len, matches.values())),
        "match_definition": "directed gene pair + exact projected breakpoints + exact internal genomic block boundaries; outer RNA termini ignored",
        "nonmatch_interpretation": "No exact structure match in this normal dataset; not proof of cancer specificity",
    }
    (args.output_dir / "normal_structure_match_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
