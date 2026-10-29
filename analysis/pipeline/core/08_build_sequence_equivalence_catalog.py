#!/usr/bin/env python3
"""Catalog exact sequence equivalence without merging global isoform entities."""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path


def read_fasta(path: Path):
    records = {}
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        header = None
        parts = []
        for line in handle:
            line = line.strip()
            if line.startswith(">"):
                if header is not None:
                    records[header] = "".join(parts)
                full_header = line[1:]
                header = full_header.split("|entity=", 1)[0]
                parts = []
            elif line:
                parts.append(line)
        if header is not None:
            records[header] = "".join(parts)
    return records


def read_audit(path: Path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as handle:
        return {row["feature_id"]: row for row in csv.DictReader(handle, delimiter="\t")}


def feature_parts(feature_id: str):
    parts = feature_id.split("|", 6)
    if len(parts) != 7:
        raise ValueError(f"Unexpected feature_id: {feature_id}")
    return {
        "fusion_name": parts[0], "left_gene": parts[1], "right_gene": parts[2],
        "left_breakpoint": parts[3], "right_breakpoint": parts[4],
        "splice_type": parts[5], "internal_junction_chain": parts[6],
    }


def classify_group(members, audit):
    parsed = [feature_parts(member) for member in members]
    pairs = {(row["left_gene"], row["right_gene"]) for row in parsed}
    breakpoints = {(row["left_breakpoint"], row["right_breakpoint"]) for row in parsed}
    splice_types = {row["splice_type"] for row in parsed}
    chains = {row["internal_junction_chain"] for row in parsed}
    projected = {audit.get(member, {}).get("projected_block_chain", "") for member in members}
    if len(pairs) > 1 and len(breakpoints) == 1 and len(projected) == 1:
        return "OVERLAPPING_ANNOTATION_ALIAS", "REVIEW_GENE_ASSIGNMENT"
    if len(pairs) > 1:
        return "DISTINCT_LOCUS_IDENTICAL_SEQUENCE", "REVIEW_HOMOLOGY_OR_REPEAT"
    if len(breakpoints) > 1:
        return "BREAKPOINT_COORDINATE_EQUIVALENT", "REVIEW_BREAKPOINT_REDUNDANCY"
    if len(splice_types) > 1:
        return "SPLICE_TYPE_LABEL_EQUIVALENT", "REVIEW_SPLICE_CLASSIFICATION"
    if len(chains) > 1:
        return "JUNCTION_CHAIN_LABEL_EQUIVALENT", "REVIEW_ISOFORM_CLUSTERING"
    return "UNEXPECTED_DUPLICATE_FEATURE", "REVIEW_REQUIRED"


def write_fasta(path: Path, records):
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        for header, sequence in records:
            handle.write(f">{header}\n")
            for start in range(0, len(sequence), 80):
                handle.write(sequence[start:start + 80] + "\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sequence-fasta", type=Path, required=True)
    parser.add_argument("--sequence-audit", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    sequences = read_fasta(args.sequence_fasta)
    audit = read_audit(args.sequence_audit)
    by_digest = defaultdict(list)
    for feature_id, sequence in sequences.items():
        by_digest[hashlib.sha256(sequence.encode()).hexdigest()].append(feature_id)

    rows = []
    unique_records = []
    class_counts = Counter()
    for digest, members in sorted(by_digest.items()):
        members = sorted(members)
        equivalence_id = "SEQEQ_" + digest[:20]
        representative = members[0]
        sequence = sequences[representative]
        if len(members) == 1:
            group_class, review_status = "UNIQUE_SEQUENCE", "NO_REVIEW_REQUIRED"
        else:
            group_class, review_status = classify_group(members, audit)
        class_counts[group_class] += 1
        unique_records.append((
            f"{equivalence_id}|member_count={len(members)}|representative_feature_id={representative}",
            sequence,
        ))
        for feature_id in members:
            parsed = feature_parts(feature_id)
            rows.append({
                "feature_id": feature_id,
                "sequence_equivalence_id": equivalence_id,
                "sequence_sha256": digest,
                "sequence_length": len(sequence),
                "equivalence_group_size": len(members),
                "equivalence_class": group_class,
                "review_status": review_status,
                "representative_feature_id": representative,
                "is_sequence_representative": str(feature_id == representative).upper(),
                "merge_global_isoform_entities": "FALSE",
                **parsed,
            })

    table = args.output_dir / "global_hc_isoform_sequence_equivalence.tsv.gz"
    with gzip.open(table, "wt", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), delimiter="\t", lineterminator="\n")
        writer.writeheader(); writer.writerows(rows)
    write_fasta(args.output_dir / "global_hc_unique_reference_sequences.fa.gz", unique_records)

    duplicate_groups = sum(len(members) > 1 for members in by_digest.values())
    duplicate_records = sum(len(members) for members in by_digest.values() if len(members) > 1)
    summary = {
        "global_isoform_entities": len(sequences),
        "unique_sequences": len(by_digest),
        "exact_sequence_equivalence_groups": duplicate_groups,
        "entities_in_nonunique_sequence_groups": duplicate_records,
        "redundant_sequence_copies_avoided": len(sequences) - len(by_digest),
        "equivalence_class_group_counts": dict(class_counts),
        "policy": ("Deduplicate nucleotide storage only. Preserve all global feature_id entities; "
                   "exact sequence identity alone is insufficient evidence to merge biological isoforms."),
    }
    (args.output_dir / "global_hc_isoform_sequence_equivalence.summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
