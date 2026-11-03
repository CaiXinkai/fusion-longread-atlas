#!/usr/bin/env python3
"""Select junction-crossing TransDecoder protein/CDS records."""
from __future__ import annotations

import argparse
import csv
import gzip
from pathlib import Path


def open_text(path: Path, mode: str = "rt"):
    if str(path).endswith(".gz"):
        return gzip.open(path, mode, encoding="utf-8", newline="")
    return path.open(mode.replace("t", ""), encoding="utf-8", newline="")


def read_ids(path: Path) -> set[str]:
    with open_text(path) as handle:
        return {
            row["orf_id"] for row in csv.DictReader(handle, delimiter="\t")
            if row["orf_crosses_fusion_junction"] == "TRUE"
        }


def filter_fasta(source: Path, target: Path, selected: set[str]) -> int:
    keep = False
    count = 0
    with open_text(source) as ih, open_text(target, "wt") as oh:
        for raw in ih:
            if raw.startswith(">"):
                record_id = raw[1:].split()[0]
                keep = record_id in selected
                if keep:
                    count += 1
            if keep:
                oh.write(raw)
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annotation", required=True, type=Path)
    parser.add_argument("--peptides", required=True, type=Path)
    parser.add_argument("--cds", required=True, type=Path)
    parser.add_argument("--output-peptides", required=True, type=Path)
    parser.add_argument("--output-cds", required=True, type=Path)
    args = parser.parse_args()
    selected = read_ids(args.annotation)
    args.output_peptides.parent.mkdir(parents=True, exist_ok=True)
    peptide_count = filter_fasta(args.peptides, args.output_peptides, selected)
    cds_count = filter_fasta(args.cds, args.output_cds, selected)
    if peptide_count != cds_count:
        raise RuntimeError(f"Selected peptide/CDS count mismatch: {peptide_count} != {cds_count}")
    print(f"Selected {peptide_count:,} junction-crossing ORFs")


if __name__ == "__main__":
    main()
