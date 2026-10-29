#!/usr/bin/env python3
"""Annotate cancer calls against the GTEx normal recurrent chimera catalogue."""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import re
from collections import defaultdict
from pathlib import Path


BP_RE = re.compile(r"^(?:chr)?([^:]+):(\d+):([+-])$", re.I)
LEVEL_FILES = {
    "gene_pair": "01_cancer_only_high_confidence_gene_pair_sample_calls.tsv.gz",
    "breakpoint": "01_cancer_only_high_confidence_breakpoint_sample_calls.tsv.gz",
    "isoform": "01_cancer_only_high_confidence_isoform_sample_calls.tsv.gz",
}


def clean(x):
    return "" if x is None else str(x).strip()


def norm_chr(x):
    return re.sub(r"^chr", "", clean(x), flags=re.I).upper().replace("MT", "M")


def parse_feature_breakpoints(row):
    parts = clean(row.get("feature_id")).split("|")
    if len(parts) < 5:
        return None
    a, b = BP_RE.match(parts[3]), BP_RE.match(parts[4])
    if not a or not b:
        return None
    return (norm_chr(a.group(1)), int(a.group(2)), a.group(3),
            norm_chr(b.group(1)), int(b.group(2)), b.group(3))


def read_normal(path):
    by_pair = defaultdict(list)
    with gzip.open(path, "rt", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            pair = (clean(row["left_gene"]).upper(), clean(row["right_gene"]).upper())
            by_pair[pair].append((
                norm_chr(row["left_chr"]), int(row["left_breakpoint"]), clean(row["left_strand"]),
                norm_chr(row["right_chr"]), int(row["right_breakpoint"]), clean(row["right_strand"]),
                clean(row["fusion_type"]),
            ))
    return by_pair


def match_breakpoint(query, refs, tolerance):
    if query is None:
        return None
    candidates = []
    for ref in refs:
        if query[0] != ref[0] or query[3] != ref[3]:
            continue
        if query[2] != ref[2] or query[5] != ref[5]:
            continue
        dl, dr = abs(query[1] - ref[1]), abs(query[4] - ref[4])
        if dl <= tolerance and dr <= tolerance:
            candidates.append((max(dl, dr), dl + dr, dl, dr, ref))
    return min(candidates) if candidates else None


def main():
    project_root = Path(__file__).resolve().parents[3]
    reference_root = project_root / "analysis_WithoutNormalSample" / "reference"
    result_root = project_root / "analysis" / "result"
    parser = argparse.ArgumentParser()
    parser.add_argument("--normal-reference", type=Path, default=reference_root / "GTEx_Singh2020" / "processed" / "gtex_normal_recurrent_breakpoints_grch38.tsv.gz")
    parser.add_argument("--calls-dir", type=Path, default=result_root / "01.cancer_only_calls")
    parser.add_argument("--output-dir", type=Path, default=result_root / "02.external_normal_annotation")
    parser.add_argument("--breakpoint-tolerance", type=int, default=10)
    args = parser.parse_args()
    normal = read_normal(args.normal_reference)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    audit = {"breakpoint_tolerance_bp": args.breakpoint_tolerance, "levels": {}}

    extra = [
        "gtex_normal_directional_gene_pair_match", "gtex_normal_breakpoint_match",
        "gtex_normal_breakpoint_tolerance_bp", "gtex_normal_min_left_distance_bp",
        "gtex_normal_min_right_distance_bp", "gtex_normal_reference_breakpoint_count",
        "external_normal_evidence", "cancer_specificity_interpretation",
    ]
    for level, filename in LEVEL_FILES.items():
        src = args.calls_dir / filename
        dst = args.output_dir / f"02_{level}_sample_calls_with_gtex_normal_annotation.tsv.gz"
        counts = defaultdict(int)
        with gzip.open(src, "rt", encoding="utf-8-sig", newline="") as ih, \
             gzip.open(dst, "wt", encoding="utf-8", newline="") as oh:
            reader = csv.DictReader(ih, delimiter="\t")
            fields = list(reader.fieldnames or []) + extra
            writer = csv.DictWriter(oh, fieldnames=fields, delimiter="\t", lineterminator="\n", extrasaction="ignore")
            writer.writeheader()
            for row in reader:
                pair = (clean(row.get("left_gene")).upper(), clean(row.get("right_gene")).upper())
                refs = normal.get(pair, [])
                pair_match = bool(refs)
                bp_result = match_breakpoint(parse_feature_breakpoints(row), refs, args.breakpoint_tolerance) if level != "gene_pair" else None
                bp_match = bp_result is not None
                if bp_match:
                    evidence = "GTEx_normal_breakpoint_match"
                    interpretation = "normal_supported_not_cancer_specific"
                elif pair_match:
                    evidence = "GTEx_normal_gene_pair_match_only"
                    interpretation = "normal_gene_pair_reported_breakpoint_or_isoform_unresolved"
                else:
                    evidence = "not_reported_in_GTEx_recurrent_reference"
                    interpretation = "candidate_cancer_associated_requires_additional_normal_validation"
                row.update({
                    "gtex_normal_directional_gene_pair_match": str(pair_match).upper(),
                    "gtex_normal_breakpoint_match": "NA" if level == "gene_pair" else str(bp_match).upper(),
                    "gtex_normal_breakpoint_tolerance_bp": args.breakpoint_tolerance if level != "gene_pair" else "",
                    "gtex_normal_min_left_distance_bp": bp_result[2] if bp_result else "",
                    "gtex_normal_min_right_distance_bp": bp_result[3] if bp_result else "",
                    "gtex_normal_reference_breakpoint_count": len(refs),
                    "external_normal_evidence": evidence,
                    "cancer_specificity_interpretation": interpretation,
                })
                writer.writerow(row); counts[evidence] += 1
        audit["levels"][level] = dict(counts)
    audit["limitation"] = "No-match means not reported in this filtered GTEx reference; it does not prove cancer specificity. GTEx S3 has no long-read isoform structure."
    (args.output_dir / "02_external_normal_annotation_audit.json").write_text(json.dumps(audit, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(audit, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
