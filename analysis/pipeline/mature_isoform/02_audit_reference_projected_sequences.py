#!/usr/bin/env python3
"""Audit reference-projected fusion RNA segments before protein annotation.

The raw-read reconstruction produces *observed-span* sequences.  A successful
projection proves that the reported segment has read-supported genomic splice
structure; it does not by itself prove 5' and 3' transcript completeness.
This program makes that distinction explicit, writes an EML4--ALK audit when
present, and exports a conservative HQ FASTA for the next ORF/domain stage.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
from collections import Counter
from pathlib import Path


def open_text(path: Path):
    return gzip.open(path, "rt", encoding="utf-8", newline="") if path.suffix == ".gz" else path.open("r", encoding="utf-8", newline="")


def parse_header(header: str) -> dict[str, str]:
    return dict(item.split("=", 1) for item in header.split("|") if "=" in item)


def write_fasta(path: Path, records: list[tuple[str, str]]) -> None:
    with gzip.open(path, "wt", encoding="utf-8") as out:
        for header, sequence in records:
            out.write(f">{header}\n")
            for offset in range(0, len(sequence), 80):
                out.write(sequence[offset:offset + 80] + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--best-sequences", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    with open_text(args.audit) as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    pass_rows = [row for row in rows if row.get("status") == "PASS"]
    eml4 = [row for row in rows if row.get("fusion_name") == "EML4--ALK"]

    for row in rows:
        row["rna_sequence_interpretation"] = (
            "READ_SUPPORTED_REFERENCE_PROJECTED_OBSERVED_SPAN" if row.get("status") == "PASS" else "NO_USABLE_SEQUENCE"
        )
        row["full_length_rna_status"] = "NOT_ASSESSED_BY_THIS_WORKFLOW"
        row["orf_input_tier"] = (
            "HQ_ELIGIBLE_PENDING_TERMINAL_QC" if row.get("sequence_class") == "HQ_REFERENCE_PROJECTED" else
            "LOW_SUPPORT_RETAIN_FOR_REVIEW" if row.get("status") == "PASS" else "NOT_ELIGIBLE"
        )

    fields = list(rows[0]) if rows else []
    with (args.output_dir / "reference_projected_sequence_qc.tsv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t", extrasaction="ignore")
        writer.writeheader(); writer.writerows(rows)
    with (args.output_dir / "eml4_alk_reference_projected_audit.tsv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t", extrasaction="ignore")
        writer.writeheader(); writer.writerows(eml4)

    hq_records: list[tuple[str, str]] = []
    with open_text(args.best_sequences) as handle:
        header: str | None = None
        chunks: list[str] = []
        for raw in handle:
            line = raw.strip()
            if line.startswith(">"):
                if header is not None:
                    parts = parse_header(header)
                    if parts.get("class") == "HQ_REFERENCE_PROJECTED":
                        hq_records.append((header, "".join(chunks)))
                header, chunks = line[1:], []
            elif line:
                chunks.append(line)
        if header is not None:
            parts = parse_header(header)
            if parts.get("class") == "HQ_REFERENCE_PROJECTED":
                hq_records.append((header, "".join(chunks)))
    write_fasta(args.output_dir / "hq_observed_span_sequences_pending_terminal_qc.fa.gz", hq_records)

    summary = {
        "all_sample_level_calls": len(rows),
        "passed_sample_level_sequences": len(pass_rows),
        "best_hq_sequences_pending_terminal_qc": len(hq_records),
        "eml4_alk_sample_level_calls": len(eml4),
        "eml4_alk_passed_sequences": sum(row.get("status") == "PASS" for row in eml4),
        "sequence_classes": dict(Counter(row.get("sequence_class", "") for row in rows)),
        "full_length_rna_claim": "not made; terminal completeness QC is required",
    }
    (args.output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
