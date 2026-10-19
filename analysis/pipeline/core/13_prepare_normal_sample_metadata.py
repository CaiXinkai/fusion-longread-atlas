#!/usr/bin/env python3
"""Build the normal-only sample manifest consumed by step 03."""
from __future__ import annotations

import argparse
import csv
from pathlib import Path


def clean(value):
    return str(value or "").strip()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--normal-tags", type=Path, required=True)
    parser.add_argument("--canonical-metadata", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    with args.canonical_metadata.open(encoding="utf-8-sig", newline="") as handle:
        canonical_rows = list(csv.DictReader(handle, delimiter="\t"))
        canonical_fields = list(canonical_rows[0]) if canonical_rows else []
    canonical = {clean(row.get("sample_id")): row for row in canonical_rows}

    with args.normal_tags.open(encoding="utf-8-sig", newline="") as handle:
        tags = list(csv.DictReader(handle))
    if len({clean(row.get("sample_id")) for row in tags}) != len(tags):
        raise SystemExit("Duplicate sample_id in normal tag table")

    required = ["sample_id", "cohort", "cell_line", "cancer", "project", "platform",
                "mapped_reads", "mapping_rate", "alignment_report_found"]
    fields = list(dict.fromkeys(canonical_fields + required))
    output = []
    for tag in tags:
        sample = clean(tag.get("sample_id"))
        if not sample:
            continue
        row = dict(canonical.get(sample, {}))
        row.update({
            "sample_id": sample,
            "cohort": "Normal",
            "cell_line": clean(tag.get("cell_line")) or "Unspecified",
            "cancer": clean(tag.get("cancer")) or "Unspecified",
            "project": clean(tag.get("project")) or clean(row.get("project")) or "Unspecified",
            "platform": clean(row.get("platform")) or "Unspecified",
        })
        output.append(row)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t",
                                extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(output)
    print(f"Prepared {len(output):,} normal samples: {args.output}")


if __name__ == "__main__":
    main()
