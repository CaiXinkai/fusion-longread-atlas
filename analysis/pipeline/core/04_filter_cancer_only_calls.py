#!/usr/bin/env python3
"""Create cancer-only high-confidence call tables from the existing Step 01."""
from __future__ import annotations

import argparse
import csv
import gzip
import json
from pathlib import Path


FILES = {
    "gene_pair": "01_high_confidence_gene_pair_sample_calls.tsv.gz",
    "breakpoint": "01_high_confidence_breakpoint_sample_calls.tsv.gz",
    "isoform": "01_high_confidence_isoform_sample_calls.tsv.gz",
}


def read_ids(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return {row["sample_id"] for row in csv.DictReader(handle, delimiter="\t")}


def write_tsv(path, rows, fields):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader(); writer.writerows(rows)


def main():
    project = Path(__file__).resolve().parents[3]
    base = project / "analysis_WithoutNormalSample"
    parser = argparse.ArgumentParser()
    parser.add_argument("--cancer-samples", type=Path, default=base / "result" / "00.cancer_samples" / "00_cancer_samples.tsv")
    parser.add_argument("--step01-dir", type=Path, default=project / "analysis" / "result" / "01.recommended_ctat_ffpm0_plus_hc3")
    parser.add_argument("--output-dir", type=Path, default=base / "result" / "01.cancer_only_calls")
    args = parser.parse_args()
    wanted = read_ids(args.cancer_samples)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    summary = {"authoritative_cancer_sample_n": len(wanted), "levels": {}}
    per_sample = {sample: {"sample_id": sample} for sample in wanted}

    for level, name in FILES.items():
        src, dst = args.step01_dir / name, args.output_dir / name.replace("01_", "01_cancer_only_")
        sample_ids, row_n = set(), 0
        with gzip.open(src, "rt", encoding="utf-8-sig", newline="") as ih, \
             gzip.open(dst, "wt", encoding="utf-8", newline="") as oh:
            reader = csv.DictReader(ih, delimiter="\t")
            fields = list(reader.fieldnames or [])
            writer = csv.DictWriter(oh, fieldnames=fields, delimiter="\t", lineterminator="\n", extrasaction="ignore")
            writer.writeheader()
            for row in reader:
                if row.get("sample_id", "").strip() not in wanted:
                    continue
                row["cohort"] = "Cancer"
                writer.writerow(row)
                sample_ids.add(row["sample_id"].strip()); row_n += 1
                key = f"{level}_call_count"
                per_sample[row["sample_id"].strip()][key] = per_sample[row["sample_id"].strip()].get(key, 0) + 1
        summary["levels"][level] = {
            "rows": row_n, "samples_with_calls": len(sample_ids),
            "output": str(dst.resolve()),
        }
    availability = []
    for sample in sorted(wanted):
        row = per_sample[sample]
        for level in FILES:
            row.setdefault(f"{level}_call_count", 0)
        row["has_any_high_confidence_call"] = str(any(row[f"{level}_call_count"] > 0 for level in FILES)).upper()
        availability.append(row)
    fields = ["sample_id"] + [f"{level}_call_count" for level in FILES] + ["has_any_high_confidence_call"]
    write_tsv(args.output_dir / "01_cancer_sample_high_confidence_call_counts.tsv", availability, fields)
    summary["samples_with_any_high_confidence_call"] = sum(x["has_any_high_confidence_call"] == "TRUE" for x in availability)
    summary["samples_without_any_high_confidence_call_or_input"] = sum(x["has_any_high_confidence_call"] != "TRUE" for x in availability)
    summary["important_missingness_rule"] = "Samples absent from Step 01 remain missing, not fusion-negative."
    (args.output_dir / "01_cancer_only_filter_audit.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
