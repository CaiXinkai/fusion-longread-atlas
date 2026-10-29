#!/usr/bin/env python3
"""Normalize structural-QC-passed fusion FASTA headers for TransDecoder."""
from __future__ import annotations

import argparse
import csv
import gzip
from pathlib import Path


def open_text(path: Path, mode: str):
    if str(path).endswith(".gz"):
        return gzip.open(path, mode, encoding="utf-8")
    return path.open(mode.replace("t", ""), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--id-map", required=True, type=Path)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)

    seen = set()
    count = 0
    mappings = []
    with open_text(args.input, "rt") as source, open_text(args.output, "wt") as target:
        for raw in source:
            if raw.startswith(">"):
                isoform_id = raw[1:].strip().split("|junction_offset=", 1)[0]
                if not isoform_id:
                    raise ValueError("Encountered an empty FASTA identifier")
                if isoform_id in seen:
                    raise ValueError(f"Duplicate FASTA identifier: {isoform_id}")
                seen.add(isoform_id)
                count += 1
                compact_id = f"FISO{count:08d}"
                mappings.append({"transdecoder_transcript_id": compact_id,
                                 "isoform_id": isoform_id})
                target.write(f">{compact_id}\n")
            else:
                target.write(raw.upper().replace("U", "T"))
    args.id_map.parent.mkdir(parents=True, exist_ok=True)
    with open_text(args.id_map, "wt") as handle:
        writer = csv.DictWriter(handle,
                                fieldnames=["transdecoder_transcript_id", "isoform_id"],
                                delimiter="\t", lineterminator="\n")
        writer.writeheader(); writer.writerows(mappings)
    print(f"Prepared {count:,} fusion isoform sequences: {args.output}")


if __name__ == "__main__":
    main()
