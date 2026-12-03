#!/usr/bin/env python3
"""Build the static fusion-specific split-read view consumed by the web UI."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

import pysam


def parse_locus(value: str) -> tuple[str, int, int]:
    chrom, span = value.replace(",", "").split(":", 1)
    start, end = span.split("-", 1)
    return chrom, int(start), int(end)


def clipped_blocks(record: pysam.AlignedSegment, start: int, end: int) -> list[list[int]]:
    return [[max(a + 1, start), min(b, end)] for a, b in record.get_blocks() if b >= start and a + 1 <= end]


def coverage(reads: list[dict], side: str, start: int, end: int, bins: int = 180) -> list[int]:
    width = (end - start + 1) / bins
    values = [0] * bins
    for read in reads:
        covered_bins: set[int] = set()
        for block_start, block_end in read[side]["blocks"]:
            first = max(0, int((block_start - start) / width))
            last = min(bins - 1, int((block_end - start) / width))
            for index in range(first, last + 1):
                bin_start = start + index * width
                bin_end = bin_start + width
                if block_end >= bin_start and block_start <= bin_end:
                    covered_bins.add(index)
        for index in covered_bins:
            values[index] += 1
    return values


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--bam", required=True, type=Path)
    parser.add_argument("--metadata", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    metadata = json.loads(args.metadata.read_text(encoding="utf-8"))
    left_chrom, left_start, left_end = parse_locus(metadata["left"]["locus"])
    right_chrom, right_start, right_end = parse_locus(metadata["right"]["locus"])
    grouped: dict[str, list[pysam.AlignedSegment]] = defaultdict(list)
    with pysam.AlignmentFile(args.bam) as alignment:
        for record in alignment.fetch(until_eof=True):
            if not record.is_unmapped and not record.is_secondary:
                grouped[record.query_name].append(record)

    reads = []
    for name, records in sorted(grouped.items()):
        sides = {}
        for side, (chrom, start, end) in {
            "left": (left_chrom, left_start, left_end),
            "right": (right_chrom, right_start, right_end),
        }.items():
            candidates = [r for r in records if r.reference_name == chrom and r.reference_end >= start and r.reference_start + 1 <= end]
            if not candidates:
                break
            record = max(candidates, key=lambda r: sum(b - a for a, b in r.get_blocks()))
            sides[side] = {
                "start": max(record.reference_start + 1, start),
                "end": min(record.reference_end, end),
                "strand": "-" if record.is_reverse else "+",
                "mapq": record.mapping_quality,
                "supplementary": record.is_supplementary,
                "blocks": clipped_blocks(record, start, end),
            }
        if len(sides) == 2:
            reads.append({"id": name, **sides})

    payload = {
        "releaseId": metadata["releaseId"],
        "assembly": metadata["assembly"],
        "sampleId": metadata["sampleId"],
        "fusion": metadata["fusion"],
        "left": {**metadata["left"], "window": [left_start, left_end]},
        "right": {**metadata["right"], "window": [right_start, right_end]},
        "candidateReadCount": len(grouped),
        "pairedSplitReadCount": len(reads),
        "coverage": {
            "left": coverage(reads, "left", left_start, left_end),
            "right": coverage(reads, "right", right_start, right_end),
        },
        "reads": reads,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


if __name__ == "__main__":
    main()
