#!/usr/bin/env python3
"""Publish every PASS sample's observed-span RNA and genomic exon blocks.

The HC feature ID is retained solely as provenance. No old annotation-derived
isoform structure or best-across-samples representative sequence is used here.
"""

import argparse
import csv
import gzip
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path


BLOCK = re.compile(r"^([^:]+):(\d+)-(\d+):([+-])$")


def fasta_rows(path):
    header, parts = None, []
    with gzip.open(path, "rt", encoding="utf-8") as handle:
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


def blocks(value):
    result = []
    for item in value.split(";"):
        match = BLOCK.fullmatch(item)
        if not match:
            raise ValueError(f"Invalid genomic exon block: {item!r}")
        chrom, start, end, strand = match.groups()
        start, end = int(start), int(end)
        if start > end:
            raise ValueError(f"Reversed genomic exon block: {item!r}")
        result.append({"chromosome": chrom, "start": start, "end": end, "strand": strand})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--calls", type=Path, required=True)
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--fasta", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()

    calls = json.loads(args.calls.read_text(encoding="utf-8"))
    call_by_key = {(row["sampleId"], row["isoformId"]): row for row in calls}
    if len(call_by_key) != len(calls):
        raise ValueError("Duplicate sample/feature keys in sequence-supported calls")
    feature_by_fasta_key = {
        (sample, hashlib.sha256(feature.encode()).hexdigest()[:20]): feature
        for sample, feature in call_by_key
    }

    audit_by_key = {}
    with gzip.open(args.audit, "rt", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            if row["status"] != "PASS":
                continue
            key = (row["sample_id"], row["feature_id"])
            if key in audit_by_key:
                raise ValueError(f"Duplicate PASS audit row: {key}")
            audit_by_key[key] = row
    if set(audit_by_key) != set(call_by_key):
        raise ValueError(f"Audit/call keys differ: audit={len(audit_by_key)} calls={len(call_by_key)}")

    shards = defaultdict(lambda: defaultdict(list))
    seen = set()
    for header, sequence in fasta_rows(args.fasta):
        fields = dict(part.split("=", 1) for part in header.split("|") if "=" in part)
        key = (fields["sample"], fields["isoform_key"])
        if key in seen:
            raise ValueError(f"Duplicate sample-level FASTA key: {key}")
        seen.add(key)
        feature_id = feature_by_fasta_key.get(key)
        if feature_id is None:
            raise ValueError(f"FASTA record has no sample-level call: {key}")
        call = call_by_key[(key[0], feature_id)]
        audit = audit_by_key[(key[0], feature_id)]
        left, right = blocks(audit["left_blocks"]), blocks(audit["right_blocks"])
        left_length = sum(item["end"] - item["start"] + 1 for item in left)
        total_length = left_length + sum(item["end"] - item["start"] + 1 for item in right)
        if total_length != len(sequence) or left_length != int(fields["junction_offset"]):
            raise ValueError(f"Sequence/block mismatch: {key}")
        if len(sequence) != int(audit["sequence_length"]):
            raise ValueError(f"Sequence/audit length mismatch: {key}")
        pair_id = call["pairId"]
        shard = sum(map(ord, pair_id)) % 64
        shards[shard][pair_id].append({
            **call,
            "sequence": sequence.upper(),
            "sequenceLength": len(sequence),
            "sequenceSha256": hashlib.sha256(sequence.upper().encode()).hexdigest(),
            "junctionOffset": left_length,
            "leftBlocks": left,
            "rightBlocks": right,
            "projectedLeftBreakpoint": audit["projected_left_breakpoint"],
            "projectedRightBreakpoint": audit["projected_right_breakpoint"],
            "projectionMethod": audit["projection_method"],
            "medianAlignmentIdentity": audit["median_alignment_identity"],
            "modalChainFraction": audit["modal_chain_fraction"],
            "chosenRawRead": audit["chosen_raw_id"],
        })
    if len(seen) != len(calls):
        raise ValueError(f"FASTA/call counts differ: FASTA={len(seen)} calls={len(calls)}")

    args.output_dir.mkdir(parents=True, exist_ok=True)
    for shard in range(64):
        pairs = shards[shard]
        for records in pairs.values():
            records.sort(key=lambda row: (-int(row["supportReads"]), row["sampleId"], row["isoformId"]))
        (args.output_dir / f"{shard:02d}.json").write_text(
            json.dumps(pairs, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
        )
    print(json.dumps({"sample_level_sequences": len(seen),
                      "gene_pairs": len({row["pairId"] for row in calls}),
                      "output_dir": str(args.output_dir)}))


if __name__ == "__main__":
    main()
