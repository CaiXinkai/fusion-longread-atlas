#!/usr/bin/env python3
"""Cell-line-level recurrence and pan-cancer summaries.

Sample accessions are retained only for provenance. Multiple libraries or runs
from the same cell line contribute one cell-line presence observation.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
from collections import defaultdict
from pathlib import Path


LEVELS = ("gene_pair", "breakpoint", "isoform")


def clean(x):
    return "" if x is None else str(x).strip()


def read_sample_metadata(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    return {r["sample_id"]: r for r in rows}


def read_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def write_tsv(path, rows, fields):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader(); writer.writerows(rows)


def main():
    base = Path(__file__).resolve().parents[3] / "analysis_WithoutNormalSample"
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample-metadata", type=Path, default=base / "result" / "00.cancer_samples" / "00_cancer_samples.tsv")
    parser.add_argument("--sample-availability", type=Path, default=base / "result" / "00.cancer_samples" / "00_cancer_sample_call_availability.tsv")
    parser.add_argument("--annotation-dir", type=Path, default=base / "result" / "02.external_normal_annotation")
    parser.add_argument("--output-dir", type=Path, default=base / "result" / "03.pan_cancer_statistics")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    meta = read_sample_metadata(args.sample_metadata)
    cancer_sample_den = defaultdict(set)
    cancer_cell_line_den = defaultdict(set)
    for sample, row in meta.items():
        cancer = clean(row.get("cancer")) or "Unspecified"
        cell_line = clean(row.get("cell_line")) or f"UNRESOLVED:{sample}"
        cancer_sample_den[cancer].add(sample)
        cancer_cell_line_den[cancer].add(cell_line)
    available_sample_den = defaultdict(set)
    available_cell_line_den = defaultdict(set)
    for row in read_rows(args.sample_availability):
        if clean(row.get("included_in_existing_step01")).upper() != "TRUE":
            continue
        cancer = clean(row.get("cancer")) or "Unspecified"
        sample = clean(row.get("sample_id"))
        cell_line = clean(row.get("cell_line")) or f"UNRESOLVED:{sample}"
        available_sample_den[cancer].add(sample)
        available_cell_line_den[cancer].add(cell_line)
    summary = {
        "analysis_unit": "cell_line",
        "sample_role": "provenance_only",
        "authoritative_cancer_sample_n": len(meta),
        "authoritative_cancer_cell_line_n": len(set().union(*cancer_cell_line_den.values())),
        "authoritative_cancer_type_cell_line_counts": {k: len(v) for k, v in sorted(cancer_cell_line_den.items())},
        "step01_available_cancer_sample_n": sum(len(v) for v in available_sample_den.values()),
        "step01_available_cancer_cell_line_n": len(set().union(*available_cell_line_den.values())),
        "analysis_cancer_type_cell_line_denominators": {k: len(v) for k, v in sorted(available_cell_line_den.items())},
        "sample_provenance_counts": {k: len(v) for k, v in sorted(cancer_sample_den.items())},
    }

    for level in LEVELS:
        path = args.annotation_dir / f"02_{level}_sample_calls_with_gtex_normal_annotation.tsv.gz"
        feature = defaultdict(lambda: {"samples": set(), "cell_lines": set(), "cancers": set(), "support": 0, "rows": [], "evidence": set()})
        with gzip.open(path, "rt", encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle, delimiter="\t"):
                fid = clean(row.get("feature_id"))
                x = feature[fid]
                x["samples"].add(clean(row.get("sample_id")))
                x["cell_lines"].add(clean(row.get("cell_line")))
                x["cancers"].add(clean(row.get("cancer")) or "Unspecified")
                try: x["support"] += int(float(clean(row.get("sample_support_reads")) or 0))
                except ValueError: pass
                x["rows"].append(row)
                x["evidence"].add(clean(row.get("external_normal_evidence")))
        rows = []
        for fid, x in feature.items():
            first = x["rows"][0]
            cancers = sorted(x["cancers"])
            cell_line_n = len({z for z in x["cell_lines"] if z})
            if len(cancers) >= 2:
                recurrence = "pan_cancer_recurrent"
            elif cell_line_n >= 2:
                recurrence = "cancer_type_recurrent"
            else:
                recurrence = "private_single_cell_line"
            pair_match = any(r.get("gtex_normal_directional_gene_pair_match") == "TRUE" for r in x["rows"])
            bp_match = any(r.get("gtex_normal_breakpoint_match") == "TRUE" for r in x["rows"])
            external = "GTEx_normal_breakpoint_match" if bp_match else ("GTEx_normal_gene_pair_match_only" if pair_match else "not_reported_in_GTEx_recurrent_reference")
            rows.append({
                "feature_level": level,
                "feature_id": fid,
                "fusion_name": clean(first.get("fusion_name")),
                "left_gene": clean(first.get("left_gene")),
                "right_gene": clean(first.get("right_gene")),
                "cancer_sample_count": len(x["samples"]),
                "supporting_sample_ids": ";".join(sorted(x["samples"])),
                "cancer_cell_line_count": cell_line_n,
                "supporting_cell_lines": ";".join(sorted(z for z in x["cell_lines"] if z)),
                "cancer_type_count": len(cancers),
                "cancer_types": ";".join(cancers),
                "summed_support_reads": x["support"],
                "cancer_recurrence_class": recurrence,
                "external_normal_evidence": external,
                "candidate_interpretation": "normal_supported" if external != "not_reported_in_GTEx_recurrent_reference" else "not_reported_in_reference_requires_validation",
            })
        rows.sort(key=lambda r: (-r["cancer_type_count"], -r["cancer_sample_count"], r["feature_id"]))
        write_tsv(args.output_dir / f"03_{level}_pan_cancer_catalog.tsv", rows, list(rows[0]))
        summary[level] = {
            "feature_n": len(rows),
            "pan_cancer_recurrent_n": sum(r["cancer_recurrence_class"] == "pan_cancer_recurrent" for r in rows),
            "cancer_type_recurrent_n": sum(r["cancer_recurrence_class"] == "cancer_type_recurrent" for r in rows),
            "private_single_cell_line_n": sum(r["cancer_recurrence_class"] == "private_single_cell_line" for r in rows),
            "not_reported_in_gtex_reference_n": sum(r["external_normal_evidence"] == "not_reported_in_GTEx_recurrent_reference" for r in rows),
        }
    (args.output_dir / "03_pan_cancer_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
