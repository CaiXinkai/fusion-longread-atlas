#!/usr/bin/env python3
"""Validate and stage CTAT-LR-Fusion raw-read reconstruction inputs.

This utility is intentionally local-only: it creates a manifest of the files
that should be archived and uploaded, but never uploads data or invokes Git.
It works for either cancer or normal samples and verifies the retained CTAT
core provenance required by the read-supported reconstruction workflow.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import pandas as pd


REQUIRED_SUFFIXES = (
    "fusion_isoforms.raw_reads.fa",
    "fusion_isoform_read_support.tsv",
    "fusion_isoforms.nr_metadata.tsv",
    "fusion_isoforms.raw_manifest.tsv",
    "ctat-LR-fusion.fusion_predictions.preliminary.tsv",
)

REQUIRED_COLUMNS = {
    "fusion_isoform_read_support.tsv": {"nr_isoform_id", "support_raw_ids", "support_read_ids"},
    "fusion_isoforms.nr_metadata.tsv": {
        "nr_isoform_id", "fusion_name", "left_breakpoint", "right_breakpoint"
    },
    "fusion_isoforms.raw_manifest.tsv": {"raw_id", "read_id", "fusion_name", "in_read_fasta"},
    "ctat-LR-fusion.fusion_predictions.preliminary.tsv": {
        "#FusionName", "LeftGene", "RightGene", "LeftBreakpoint", "RightBreakpoint", "LR_accessions"
    },
}


def read_header(path: Path) -> set[str]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return set(next(csv.reader(handle, delimiter="\t")))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--cohort", choices=("cancer", "normal"), required=True)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--hc-isoform-calls", type=Path, required=True,
                        help="High-confidence isoform sample calls to include in the archive")
    parser.add_argument("--sample-list", type=Path,
                        help="Optional one-column TSV (sample_id). If omitted, use workbook type.")
    args = parser.parse_args()

    root = args.project_root.resolve()
    metadata_root = root / "data" / "metadata"
    workbook = root / "outputs" / "sample_alignment_metrics" / "样本信息比对_含比对指标.xlsx"
    if not workbook.is_file():
        parser.error(f"Workbook not found: {workbook}")
    if not args.hc_isoform_calls.is_file():
        parser.error(f"High-confidence calls not found: {args.hc_isoform_calls}")

    if args.sample_list:
        with args.sample_list.open(encoding="utf-8", newline="") as handle:
            rows = csv.DictReader(handle, delimiter="\t")
            if not rows.fieldnames or "sample_id" not in rows.fieldnames:
                parser.error("--sample-list must have a sample_id column")
            samples = [str(row["sample_id"]).strip() for row in rows if str(row["sample_id"]).strip()]
    else:
        frame = pd.read_excel(workbook, sheet_name="Sheet1")
        samples = (
            frame.loc[frame["type"].astype(str).str.strip().str.lower().eq(args.cohort), "sampleID"]
            .dropna().astype(str).str.strip().tolist()
        )

    if not samples or len(samples) != len(set(samples)):
        parser.error(f"Expected non-empty unique sample IDs; got {len(samples)} total / {len(set(samples))} unique")

    args.stage = args.stage.resolve()
    args.stage.mkdir(parents=True, exist_ok=True)
    paths: list[str] = []
    missing: list[str] = []
    for sample in samples:
        core = metadata_root / sample / "core"
        if not core.is_dir():
            missing.append(f"{sample}: missing core directory")
            continue
        for suffix in REQUIRED_SUFFIXES:
            path = core / f"{sample}.{suffix}"
            if not path.is_file() or path.stat().st_size == 0:
                missing.append(str(path))
                continue
            paths.append(path.relative_to(root).as_posix())
        for suffix, expected in REQUIRED_COLUMNS.items():
            path = core / f"{sample}.{suffix}"
            if path.is_file() and path.stat().st_size:
                absent = expected - read_header(path)
                if absent:
                    missing.append(f"{path}: missing columns {sorted(absent)}")
    if missing:
        raise SystemExit("ERROR: invalid inputs:\n" + "\n".join(missing))

    sample_list = args.stage / f"{args.cohort}_sample_ids.tsv"
    sample_list.write_text("sample_id\n" + "\n".join(samples) + "\n", encoding="utf-8")
    paths += [
        args.hc_isoform_calls.resolve().relative_to(root).as_posix(),
        sample_list.relative_to(root).as_posix(),
    ]
    manifest = args.stage / f"{args.cohort}_rawread_reconstruction_paths.txt"
    manifest.write_text("\n".join(paths) + "\n", encoding="utf-8")
    report = {
        "cohort": args.cohort,
        "samples": len(samples),
        "required_files_per_sample": list(REQUIRED_SUFFIXES),
        "archive_entries": len(paths),
        "high_confidence_calls": str(args.hc_isoform_calls.resolve()),
        "status": "PASS",
    }
    (args.stage / f"{args.cohort}_input_validation.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
