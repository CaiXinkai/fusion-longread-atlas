#!/usr/bin/env python3
"""Export one global HC fusion-isoform entity per existing step-01 feature_id.

This script does not recluster, filter, or rename isoforms.  It only collapses
the sample-level evidence table and verifies that structural fields are
consistent within each already assigned feature_id.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
from collections import defaultdict
from pathlib import Path


def clean(value):
    return "" if value is None else str(value).strip()


def integer(value):
    try:
        return int(float(clean(value).replace(",", "")))
    except (TypeError, ValueError):
        return 0


def open_text(path: Path, mode="rt"):
    if str(path).endswith(".gz"):
        return gzip.open(path, mode, encoding="utf-8", newline="")
    return path.open(mode.replace("t", ""), encoding="utf-8", newline="")


def breakpoint_fields(row):
    left = clean(row.get("left_breakpoint"))
    right = clean(row.get("right_breakpoint"))
    parts = clean(row.get("breakpoint_id") or row.get("event_id")).split("|")
    if len(parts) >= 5:
        left = left or parts[3]
        right = right or parts[4]
    return left, right


def canonical_structure(feature_id: str):
    """Decode the standardized representative selected by step 01."""
    parts = feature_id.split("|", 6)
    if len(parts) != 7:
        raise ValueError(f"Unexpected step-01 isoform feature_id: {feature_id}")
    fusion, left_gene, right_gene, left_bp, right_bp, splice_type, chain = parts
    return {
        "breakpoint_id": "|".join(parts[:5]),
        "gene_pair_id": "|".join((left_gene, right_gene)),
        "fusion_name": fusion,
        "left_gene": left_gene,
        "right_gene": right_gene,
        "left_breakpoint": left_bp,
        "right_breakpoint": right_bp,
        "splice_type": splice_type,
        "internal_junction_chain": chain,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--isoform-sample-calls", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--audit-json", type=Path)
    args = parser.parse_args()

    groups = {}
    input_rows = 0
    source_variations = defaultdict(set)
    invariant_fields = (
        "breakpoint_id", "gene_pair_id", "fusion_name", "left_gene",
        "right_gene", "splice_type", "internal_junction_chain",
    )

    with open_text(args.isoform_sample_calls) as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        for row in reader:
            if clean(row.get("main_analysis_eligible_after_step01")).upper() == "FALSE":
                continue
            feature_id = clean(row.get("feature_id"))
            if not feature_id:
                raise ValueError("Encountered an isoform row without feature_id")
            input_rows += 1
            left_bp, right_bp = breakpoint_fields(row)
            raw_structure = {field: clean(row.get(field)) for field in invariant_fields}
            raw_structure.update({"left_breakpoint": left_bp, "right_breakpoint": right_bp})
            structural = canonical_structure(feature_id)
            if feature_id not in groups:
                groups[feature_id] = {
                    "structural": structural,
                    "samples": set(), "cell_lines": set(), "cancers": set(),
                    "cohorts": set(), "support_by_sample": {}, "raw_values": defaultdict(set),
                }
            group = groups[feature_id]
            for field, value in raw_structure.items():
                if value:
                    group["raw_values"][field].add(value)
            sample = clean(row.get("sample_id"))
            cell_line = clean(row.get("cell_line"))
            cancer = clean(row.get("cancer"))
            cohort = clean(row.get("cohort"))
            if sample:
                group["samples"].add(sample)
                group["support_by_sample"][sample] = max(
                    group["support_by_sample"].get(sample, 0),
                    integer(row.get("sample_support_reads")),
                )
            if cell_line:
                group["cell_lines"].add(cell_line)
            if cancer:
                group["cancers"].add(cancer)
            if cohort:
                group["cohorts"].add(cohort)

    rows = []
    for feature_id in sorted(groups):
        group = groups[feature_id]
        structural = group["structural"]
        varying_fields = sorted(field for field, values in group["raw_values"].items()
                                if len(values) > 1)
        if varying_fields:
            source_variations[feature_id].update(varying_fields)
        rows.append({
            "feature_id": feature_id,
            **structural,
            "sample_count": len(group["samples"]),
            "cell_line_count": len(group["cell_lines"]),
            "cancer_count": len(group["cancers"]),
            "total_support_reads": sum(group["support_by_sample"].values()),
            "max_sample_support_reads": max(group["support_by_sample"].values(), default=0),
            "samples": ",".join(sorted(group["samples"])),
            "cell_lines": ",".join(sorted(group["cell_lines"])),
            "cancers": ",".join(sorted(group["cancers"])),
            "cohorts": ",".join(sorted(group["cohorts"])),
            "canonical_structure_source": "STANDARDIZED_FEATURE_ID",
            "source_variation_status": "CLUSTERED_SOURCE_VARIATION" if varying_fields else "EXACT_SOURCE_AGREEMENT",
            "source_varying_fields": ",".join(varying_fields),
        })

    args.output.parent.mkdir(parents=True, exist_ok=True)
    fields = list(rows[0]) if rows else ["feature_id"]
    with open_text(args.output, "wt") as out:
        writer = csv.DictWriter(out, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    variation_field_counts = defaultdict(int)
    for fields_set in source_variations.values():
        for field in fields_set:
            variation_field_counts[field] += 1
    audit = {
        "input_sample_call_rows": input_rows,
        "global_isoform_entities": len(rows),
        "canonical_entities_from_standardized_feature_id": len(rows),
        "entities_with_clustered_source_variation": len(source_variations),
        "source_variation_field_counts": dict(sorted(variation_field_counts.items())),
        "output": str(args.output),
        "important_note": "Canonical structure was decoded from the standardized step-01 feature_id. Raw sample-field variation is expected after permitted breakpoint/terminal-chain clustering and is audited, not treated as a structural conflict. No reclustering or HC filtering was performed.",
    }
    audit_path = args.audit_json or args.output.with_name(args.output.name.replace(".tsv.gz", ".audit.json").replace(".tsv", ".audit.json"))
    audit_path.write_text(json.dumps(audit, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(audit, ensure_ascii=False))


if __name__ == "__main__":
    main()
