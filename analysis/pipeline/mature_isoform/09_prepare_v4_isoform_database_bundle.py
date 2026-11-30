#!/usr/bin/env python3
"""Prepare a compact, portable V4 mature-isoform resource bundle.

The bundle retains every global HC isoform as a row.  A sequence is included
only when its V4 representative read-supported projection exists.  Terminal
evidence is an annotation, never an ORF input filter.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import re
from pathlib import Path


BLOCK = re.compile(r":(\d+)-(\d+)")


def open_text(path: Path, mode="rt"):
    return gzip.open(path, mode, encoding="utf-8", newline="") if path.suffix == ".gz" else path.open(mode, encoding="utf-8", newline="")


def fasta(path: Path):
    header, parts = None, []
    with open_text(path) as handle:
        for raw in handle:
            line = raw.strip()
            if line.startswith(">"):
                if header is not None:
                    yield header, "".join(parts)
                header, parts = line[1:], []
            elif header is not None:
                parts.append(line)
    if header is not None:
        yield header, "".join(parts)


def left_length(blocks: str) -> int:
    return sum(int(end) - int(start) + 1 for start, end in BLOCK.findall(blocks or ""))


def read_rows(path: Path):
    with open_text(path) as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--terminal-evidence", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    audit_path = args.run_dir / "06_reference_projected_isoform_audit.tsv.gz"
    best_audit_path = args.run_dir / "06_best_hc_isoform_reference_sequence_audit.tsv.gz"
    best_fasta_path = args.run_dir / "06_best_hc_isoform_reference_sequences.fa.gz"
    required = [audit_path, best_audit_path, best_fasta_path, args.terminal_evidence]
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise FileNotFoundError("Missing required input(s):\n" + "\n".join(missing))
    args.output_dir.mkdir(parents=True, exist_ok=True)

    audit = read_rows(audit_path)
    best_audit = read_rows(best_audit_path)
    terminal = read_rows(args.terminal_evidence)
    full_length = {
        (row["sample_id"], row["feature_id"])
        for row in terminal
        if row.get("terminal_evidence_tier") == "TERMINAL_AND_CDS_SPAN_SUPPORTED"
    }
    grouped = {}
    for row in audit:
        grouped.setdefault(row["feature_id"], []).append(row)
    best_by_feature = {row["feature_id"]: row for row in best_audit}
    fasta_rows = list(fasta(best_fasta_path))
    if len(fasta_rows) != len(best_audit):
        raise RuntimeError("Best FASTA and best-audit row counts differ")

    sequence_by_feature = {}
    for (_, sequence), row in zip(fasta_rows, best_audit):
        sequence_by_feature[row["feature_id"]] = sequence.upper()

    fields = [
        "feature_id", "sequence_available", "sequence_class", "selected_sample_id",
        "selected_nr_isoform_id", "selected_support_reads", "selected_modal_chain_reads",
        "junction_offset_0based_boundary", "annotation_supported_full_length",
        "full_length_supporting_sample_count", "full_length_supporting_samples",
    ]
    output_rows = []
    for feature_id in sorted(grouped):
        rows = grouped[feature_id]
        selected = best_by_feature.get(feature_id)
        supported_samples = sorted({sample for sample, target in full_length if target == feature_id})
        record = {
            "feature_id": feature_id,
            "sequence_available": "YES" if selected else "NO",
            "sequence_class": selected.get("sequence_class", "") if selected else "",
            "selected_sample_id": selected.get("sample_id", "") if selected else "",
            "selected_nr_isoform_id": selected.get("nr_isoform_id", "") if selected else "",
            "selected_support_reads": selected.get("clean_support_reads", "") if selected else "",
            "selected_modal_chain_reads": selected.get("modal_chain_support_reads", "") if selected else "",
            "junction_offset_0based_boundary": left_length(selected.get("left_blocks", "")) if selected else "",
            "annotation_supported_full_length": "YES" if supported_samples else "NO",
            "full_length_supporting_sample_count": len(supported_samples),
            "full_length_supporting_samples": ";".join(supported_samples),
        }
        output_rows.append(record)
    resource_path = args.output_dir / "v4_mature_isoform_resource.tsv.gz"
    with open_text(resource_path, "wt") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t")
        writer.writeheader(); writer.writerows(output_rows)
    fasta_path = args.output_dir / "v4_best_read_supported_isoforms.fa.gz"
    with open_text(fasta_path, "wt") as handle:
        for row in output_rows:
            sequence = sequence_by_feature.get(row["feature_id"])
            if not sequence:
                continue
            header = "|".join(f"{key}={row[key]}" for key in fields if key not in {"full_length_supporting_samples"})
            handle.write(f">{header}\n")
            for start in range(0, len(sequence), 80):
                handle.write(sequence[start:start + 80] + "\n")
    summary = {
        "global_hc_isoforms": len(output_rows),
        "sequence_available_global_isoforms": sum(row["sequence_available"] == "YES" for row in output_rows),
        "annotation_supported_full_length_global_isoforms": sum(row["annotation_supported_full_length"] == "YES" for row in output_rows),
        "resource": str(resource_path), "fasta": str(fasta_path),
    }
    (args.output_dir / "summary.json").write_text(__import__("json").dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(__import__("json").dumps(summary))


if __name__ == "__main__":
    main()
