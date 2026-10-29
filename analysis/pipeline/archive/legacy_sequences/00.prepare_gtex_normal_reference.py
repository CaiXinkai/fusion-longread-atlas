#!/usr/bin/env python3
"""Prepare the Singh et al. 2020 GTEx normal chimeric-RNA reference.

The source workbook contains a duplicated tail in sheet S3.  The table title
states 14,114 breakpoint records (7,193 directional gene pairs), so this
script reads exactly the first 14,114 data rows beginning at row 17.  It does
not silently use the duplicated/formatted tail of the worksheet.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import re
from collections import defaultdict
from pathlib import Path

import openpyxl


S3_EXPECTED_ROWS = 14_114
S3_EXPECTED_PAIRS = 7_193


def clean(value):
    return "" if value is None else str(value).strip()


def chrom(value):
    value = clean(value)
    return value if value.lower().startswith("chr") else f"chr{value}"


def write_tsv_gz(path: Path, rows, fields):
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def sheet_rows(ws, header_row, data_start, required_first_col=True):
    headers = [clean(x.value) for x in ws[header_row]]
    last = max(i for i, name in enumerate(headers) if name) + 1
    headers = headers[:last]
    for values in ws.iter_rows(min_row=data_start, max_col=last, values_only=True):
        if required_first_col and not clean(values[0]):
            continue
        yield dict(zip(headers, values))


def main():
    here = Path(__file__).resolve().parent
    base = here.parent
    parser = argparse.ArgumentParser()
    parser.add_argument("--workbook", type=Path,
                        default=base / "reference" / "GTEx_Singh2020" / "source" / "Table S.xlsx")
    parser.add_argument("--output-dir", type=Path,
                        default=base / "reference" / "GTEx_Singh2020" / "processed")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    wb = openpyxl.load_workbook(args.workbook, read_only=True, data_only=True)

    # S3: filtered recurrent GTEx reference, GRCh38.
    ws = wb["S3"]
    fields = [clean(x.value) for x in ws[16]][:12]
    records = []
    for values in ws.iter_rows(min_row=17, max_row=16 + S3_EXPECTED_ROWS,
                               min_col=1, max_col=12, values_only=True):
        row = dict(zip(fields, values))
        records.append({
            "chimera": clean(row["Chimera"]),
            "left_gene": clean(row["GeneName1"]),
            "right_gene": clean(row["GeneName2"]),
            "left_chr": chrom(row["chr1"]),
            "left_breakpoint": int(row["Breakpoint1"]),
            "left_strand": clean(row["strand1"]),
            "right_chr": chrom(row["chr2"]),
            "right_breakpoint": int(row["Breakpoint2"]),
            "right_strand": clean(row["strand2"]),
            "left_ensembl": clean(row["EnsemblGene1"]),
            "right_ensembl": clean(row["EnsemblGene2"]),
            "fusion_type": clean(row["fusiontype"]),
            "genome_build": "GRCh38",
            "source_table": "Singh2020_Table_S3",
        })
    if len(records) != S3_EXPECTED_ROWS:
        raise SystemExit(f"S3 row-count check failed: {len(records)} != {S3_EXPECTED_ROWS}")
    pair_set = {(x["left_gene"], x["right_gene"]) for x in records}
    if len(pair_set) != S3_EXPECTED_PAIRS:
        raise SystemExit(f"S3 pair-count check failed: {len(pair_set)} != {S3_EXPECTED_PAIRS}")

    bp_fields = list(records[0])
    write_tsv_gz(args.output_dir / "gtex_normal_recurrent_breakpoints_grch38.tsv.gz",
                 records, bp_fields)

    # S5 marks chimeras present in all 53 tissues. S6 provides tissue-specific
    # recurrent calls. These are evidence labels, not independent sample calls.
    common_pairs = set()
    for row in sheet_rows(wb["S5"], 2, 3):
        left, right = clean(row.get("GeneName1")), clean(row.get("GeneName2"))
        if left and right:
            common_pairs.add((left, right))

    tissue_rows = []
    tissue_by_pair = defaultdict(set)
    for row in sheet_rows(wb["S6"], 2, 3):
        left, right = clean(row.get("GeneName1")), clean(row.get("GeneName2"))
        tissue = clean(row.get("Tissue"))
        if not left or not right:
            continue
        tissue_by_pair[(left, right)].add(tissue)
        tissue_rows.append({
            "tissue_label": tissue,
            "left_gene": left,
            "right_gene": right,
            "left_chr": chrom(row.get("chr1")),
            "left_breakpoint": int(row["Breakpoint1"]),
            "left_strand": clean(row.get("strand1")),
            "right_chr": chrom(row.get("chr2")),
            "right_breakpoint": int(row["Breakpoint2"]),
            "right_strand": clean(row.get("strand2")),
            "left_ensembl": clean(row.get("EnsemblGene1")),
            "right_ensembl": clean(row.get("EnsemblGene2")),
            "fusion_type": clean(row.get("fusiontype")),
            "genome_build": "GRCh38",
            "source_table": "Singh2020_Table_S6",
        })
    write_tsv_gz(args.output_dir / "gtex_tissue_specific_recurrent_grch38.tsv.gz",
                 tissue_rows, list(tissue_rows[0]))

    by_pair = defaultdict(list)
    for row in records:
        by_pair[(row["left_gene"], row["right_gene"])].append(row)
    pair_rows = []
    for (left, right), xs in sorted(by_pair.items()):
        pair_rows.append({
            "left_gene": left,
            "right_gene": right,
            "directional_gene_pair": f"{left}|{right}",
            "normal_breakpoint_count": len(xs),
            "fusion_types": ";".join(sorted({x["fusion_type"] for x in xs})),
            "present_in_all_53_tissues": str((left, right) in common_pairs).upper(),
            "tissue_specific_recurrent_labels": ";".join(sorted(tissue_by_pair[(left, right)])),
            "tissue_specific_label_count": len(tissue_by_pair[(left, right)]),
            "genome_build": "GRCh38",
            "source_table": "Singh2020_Table_S3_S5_S6",
        })
    write_tsv_gz(args.output_dir / "gtex_normal_directional_gene_pairs.tsv.gz",
                 pair_rows, list(pair_rows[0]))

    manifest = {
        "paper": "Singh et al. The landscape of chimeric RNAs in non-diseased tissues and cells. NAR 2020.",
        "doi": "10.1093/nar/gkz1223",
        "pmcid": "PMC7038929",
        "source_workbook": str(args.workbook.resolve()),
        "genome_build": "GRCh38",
        "normal_samples_in_study": 9495,
        "tissues_in_study": 53,
        "s3_breakpoint_records": len(records),
        "s3_directional_gene_pairs": len(pair_rows),
        "s5_common_pair_count_observed": len(common_pairs),
        "s6_tissue_specific_rows_observed": len(tissue_rows),
        "important_limitation": "S3 is a recurrent filtered short-read catalogue, not a complete negative panel and not a long-read isoform reference.",
        "s3_workbook_note": "Only the 14,114 rows declared in the S3 title are read; a duplicated worksheet tail is excluded.",
    }
    (args.output_dir / "reference_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
