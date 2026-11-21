#!/usr/bin/env python3
"""Compare translated predicted ORFs among isoforms sharing a breakpoint."""
from __future__ import annotations

import argparse
import csv
import json
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path


CODONS = {
    "TTT":"F","TTC":"F","TTA":"L","TTG":"L","TCT":"S","TCC":"S","TCA":"S","TCG":"S",
    "TAT":"Y","TAC":"Y","TAA":"*","TAG":"*","TGT":"C","TGC":"C","TGA":"*","TGG":"W",
    "CTT":"L","CTC":"L","CTA":"L","CTG":"L","CCT":"P","CCC":"P","CCA":"P","CCG":"P",
    "CAT":"H","CAC":"H","CAA":"Q","CAG":"Q","CGT":"R","CGC":"R","CGA":"R","CGG":"R",
    "ATT":"I","ATC":"I","ATA":"I","ATG":"M","ACT":"T","ACC":"T","ACA":"T","ACG":"T",
    "AAT":"N","AAC":"N","AAA":"K","AAG":"K","AGT":"S","AGC":"S","AGA":"R","AGG":"R",
    "GTT":"V","GTC":"V","GTA":"V","GTG":"V","GCT":"A","GCC":"A","GCA":"A","GCG":"A",
    "GAT":"D","GAC":"D","GAA":"E","GAG":"E","GGT":"G","GGC":"G","GGA":"G","GGG":"G",
}


def translate(sequence: str, start: int, end: int) -> str:
    coding = sequence[start:end].upper()
    return "".join(CODONS.get(coding[index:index + 3], "X") for index in range(0, len(coding) - 2, 3)).rstrip("*")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source-id", default="transdecoder_pfam_fusion_orfs_2026_11_19")
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)

    annotations = {}
    with sqlite3.connect(args.database) as db:
        for isoform_id, value in db.execute(
            "SELECT entity_id, annotation_value FROM entity_annotation "
            "WHERE source_id=? AND entity_type='isoform' AND annotation_type='orf_prediction'",
            (args.source_id,),
        ):
            annotations[isoform_id] = json.loads(value)

        by_breakpoint = defaultdict(list)
        for breakpoint_id, isoform_id, sequence in db.execute("""
            SELECT i.breakpoint_id, i.isoform_id, o.sequence
            FROM isoform i
            JOIN isoform_sequence s ON s.isoform_id=i.isoform_id
            JOIN sequence_object o ON o.sequence_id=s.sequence_id
            JOIN entity_annotation a ON a.entity_id=i.isoform_id
            WHERE a.source_id=? AND a.entity_type='isoform' AND a.annotation_type='orf_prediction'
        """, (args.source_id,)):
            annotation = annotations[isoform_id]
            start, end = int(annotation["cds_start_1based"]) - 1, int(annotation["cds_end_1based"])
            peptide = translate(sequence, start, end)
            if peptide:
                by_breakpoint[breakpoint_id].append((isoform_id, peptide))

    eligible = {bp: rows for bp, rows in by_breakpoint.items() if len(rows) >= 2}
    summary = []
    for breakpoint_id, rows in sorted(eligible.items()):
        unique = {peptide for _, peptide in rows}
        summary.append({
            "breakpoint_id": breakpoint_id,
            "isoforms_with_predicted_orf": len(rows),
            "distinct_predicted_proteins": len(unique),
            "different_predicted_orf": int(len(unique) >= 2),
        })
    with args.output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=summary[0].keys() if summary else [])
        writer.writeheader()
        writer.writerows(summary)
    different = sum(row["different_predicted_orf"] for row in summary)
    print(json.dumps({
        "breakpoints_with_at_least_two_annotated_isoforms": len(summary),
        "breakpoints_with_different_predicted_orfs": different,
        "fraction": different / len(summary) if summary else 0,
        "distribution_of_distinct_predicted_proteins": Counter(
            row["distinct_predicted_proteins"] for row in summary
        ),
        "output": str(args.output),
    }, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
