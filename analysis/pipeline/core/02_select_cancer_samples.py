#!/usr/bin/env python3
"""Select authoritative cancer samples from the canonical Step 00 metadata."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import openpyxl

def clean(x):
    return "" if x is None else str(x).strip()


def write_tsv(path, rows, fields):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader(); writer.writerows(rows)


def main():
    project = Path(__file__).resolve().parents[3]
    base = project / "analysis_WithoutNormalSample"
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample-metadata", type=Path,
                        default=project / "analysis" / "result" / "00.sample_metadata" / "00_sample_metadata.tsv")
    parser.add_argument("--sample-workbook", type=Path,
                        help="Optional legacy cancer inventory workbook; Sheet1 rows with type=cancer are selected")
    parser.add_argument("--exclude-sample", action="append", default=[],
                        help="Sample ID to remove from the authoritative cancer inventory; repeat as needed")
    parser.add_argument("--step01-dir", type=Path, default=project / "analysis" / "result" / "01.recommended_ctat_ffpm0_plus_hc3")
    parser.add_argument("--output-dir", type=Path, default=base / "result" / "00.cancer_samples")
    args = parser.parse_args()

    cancer_rows = []
    seen = set()
    excluded = {clean(x) for x in args.exclude_sample if clean(x)}
    if args.sample_workbook:
        workbook = openpyxl.load_workbook(args.sample_workbook, read_only=True, data_only=True)
        sheet = workbook["Sheet1"]
        iterator = sheet.iter_rows(values_only=True)
        headers = [clean(x) for x in next(iterator)]
        # Duplicate labels may occur to the right of the real table. Always use
        # the first occurrence of each required header.
        index = {}
        for position, header in enumerate(headers):
            index.setdefault(header, position)
        required = ("sampleID", "cancer", "description", "type")
        missing = [x for x in required if x not in index]
        if missing:
            raise SystemExit(f"Missing required Sheet1 columns: {missing}")
        for source_row, row in enumerate(iterator, 2):
            if clean(row[index["type"]]).lower() != "cancer":
                continue
            sample = clean(row[index["sampleID"]])
            if not sample or sample in seen or sample in excluded:
                continue
            seen.add(sample)
            cancer_rows.append({
                "sample_id": sample,
                "cancer": clean(row[index["cancer"]]),
                "cell_line": clean(row[index["description"]]),
                "project": "", "platform": "", "source_type": clean(row[index["type"]]),
                "source_metadata_row": source_row,
                "mapping_rate": clean(row[index["mapping_rate"]]) if "mapping_rate" in index else "",
                "total_reads": clean(row[index["total_reads"]]) if "total_reads" in index else "",
                "mapped_reads": clean(row[index["mapped_reads"]]) if "mapped_reads" in index else "",
            })
        workbook.close()
        source_description = str(args.sample_workbook.resolve())
        sample_definition = "Sheet1 type column equals cancer, excluding explicit sample IDs"
    else:
        with args.sample_metadata.open(encoding="utf-8-sig", newline="") as handle:
            for metadata_row, row in enumerate(csv.DictReader(handle, delimiter="\t"), 2):
                if clean(row.get("cohort")).lower() != "cancer":
                    continue
                sample = clean(row.get("sample_id"))
                if not sample or sample in seen or sample in excluded:
                    continue
                seen.add(sample)
                cancer_rows.append({
                    "sample_id": sample, "cancer": clean(row.get("cancer")),
                    "cell_line": clean(row.get("cell_line")), "project": clean(row.get("project")),
                    "platform": clean(row.get("platform")), "source_type": clean(row.get("cohort")),
                    "source_metadata_row": metadata_row, "mapping_rate": clean(row.get("mapping_rate")),
                    "total_reads": clean(row.get("total_reads")), "mapped_reads": clean(row.get("mapped_reads")),
                })
        source_description = str(args.sample_metadata.resolve())
        sample_definition = "00_sample_metadata.tsv cohort column equals Cancer, excluding explicit sample IDs"

    audit_file = args.step01_dir / "01_sample_inclusion_audit.tsv"
    step_rows = {}
    if audit_file.exists():
        with audit_file.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle, delimiter="\t"):
                step_rows[clean(row.get("sample_id"))] = row

    audit = []
    for row in cancer_rows:
        sample = row["sample_id"]
        old = step_rows.get(sample, {})
        included = clean(old.get("included_in_step01")).upper() == "TRUE"
        audit.append({
            **row,
            "present_in_existing_step01_audit": str(bool(old)).upper(),
            "included_in_existing_step01": str(included).upper(),
            "existing_step01_cohort": clean(old.get("cohort")),
            "fusion_call_status": "available" if included else "missing_or_not_included",
        })

    args.output_dir.mkdir(parents=True, exist_ok=True)
    write_tsv(args.output_dir / "00_cancer_samples.tsv", cancer_rows, list(cancer_rows[0]))
    canonical_rows = [{
        "sample_id": row["sample_id"], "cohort": "Cancer",
        "cell_line": row["cell_line"], "cancer": row["cancer"],
        "project": row["project"], "platform": row["platform"],
        "total_reads": row["total_reads"], "mapped_reads": row["mapped_reads"],
        "mapping_rate": row["mapping_rate"], "alignment_report_found": "",
    } for row in cancer_rows]
    write_tsv(args.output_dir / "00_cancer_sample_metadata.tsv", canonical_rows,
              list(canonical_rows[0]))
    write_tsv(args.output_dir / "00_cancer_sample_call_availability.tsv", audit, list(audit[0]))
    summary = {
        "authoritative_cancer_samples": len(cancer_rows),
        "samples_with_existing_step01_calls": sum(x["included_in_existing_step01"] == "TRUE" for x in audit),
        "samples_missing_existing_step01_calls": sum(x["included_in_existing_step01"] != "TRUE" for x in audit),
        "sample_definition": sample_definition,
        "sample_source": source_description,
        "explicitly_excluded_samples": sorted(excluded),
        "step01_directory": str(args.step01_dir.resolve()),
    }
    (args.output_dir / "00_cancer_sample_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
