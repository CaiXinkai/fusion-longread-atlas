#!/usr/bin/env python3
"""Link sample-level read-derived sequences to Step-01 HC fusion isoforms.

The exact structural association is inherited from
05_isoform_sample_sequence_mapping.tsv.gz, which was built by matching the
Step-01 internal junction chain to the sample NR isoform metadata.  This script
then joins the read-consensus audit by the unique (sample_id, nr_isoform_id)
key and extracts the corresponding FASTA records.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
from collections import Counter
from pathlib import Path


def open_text(path: Path, mode: str):
    return gzip.open(path, mode, encoding="utf-8", newline="") if path.suffix == ".gz" else path.open(mode, encoding="utf-8", newline="")


def read_rows(path: Path):
    with open_text(path, "rt") as handle:
        yield from csv.DictReader(handle, delimiter="\t")


def write_wrapped(handle, sequence: str, width: int = 80):
    for start in range(0, len(sequence), width):
        handle.write(sequence[start : start + width] + "\n")


def fasta_records(path: Path):
    with open_text(path, "rt") as handle:
        header = None
        sequence = []
        for line in handle:
            line = line.rstrip("\r\n")
            if line.startswith(">"):
                if header is not None:
                    yield header, "".join(sequence)
                header, sequence = line[1:], []
            elif header is not None:
                sequence.append(line.strip())
        if header is not None:
            yield header, "".join(sequence)


def fasta_key(header: str):
    token = header.split(None, 1)[0]
    sample, nr_isoform = token.split("|", 1)
    return sample, nr_isoform


def parse_args():
    base = Path(__file__).resolve().parent.parent
    result = base / "result" / "05.isoform_sequences"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hc-mapping", type=Path, default=result / "05_isoform_sample_sequence_mapping.tsv.gz")
    parser.add_argument("--consensus-audit", type=Path, default=result / "05_sample_isoform_read_consensus_audit.tsv.gz")
    parser.add_argument("--consensus-fasta", type=Path, default=result / "05_sample_isoform_read_consensus.fa.gz")
    parser.add_argument("--output-dir", type=Path, default=result)
    return parser.parse_args()


def main():
    args = parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    csv.field_size_limit(100_000_000)

    mapping_by_key = {}
    mapping_fields = []
    for row in read_rows(args.hc_mapping):
        if not mapping_fields:
            mapping_fields = list(row)
        key = (row["sample_id"], row["nr_isoform_id"])
        if key in mapping_by_key:
            raise ValueError(f"Non-unique HC mapping key: {key}")
        mapping_by_key[key] = row

    linked = {}
    audit_fields = []
    duplicate_audit_keys = Counter()
    for row in read_rows(args.consensus_audit):
        if not audit_fields:
            audit_fields = list(row)
        key = (row["sample_id"], row["nr_isoform_id"])
        if key not in mapping_by_key:
            continue
        if key in linked:
            duplicate_audit_keys[key] += 1
            continue
        linked[key] = row

    if duplicate_audit_keys:
        raise ValueError(f"Duplicate consensus audit keys: {len(duplicate_audit_keys)}")

    catalog_path = args.output_dir / "05_hc_read_derived_sequence_catalog.tsv.gz"
    unresolved_path = args.output_dir / "05_hc_read_derived_sequence_unresolved.tsv.gz"
    all_fasta_path = args.output_dir / "05_hc_read_derived_sequences.fa.gz"
    consensus_fasta_path = args.output_dir / "05_hc_multi_read_consensus.fa.gz"
    singleton_fasta_path = args.output_dir / "05_hc_single_read_sequences.fa.gz"
    summary_path = args.output_dir / "05_hc_read_derived_sequence_summary.json"
    coverage_path = args.output_dir / "05_hc_isoform_read_derived_sequence_coverage.tsv.gz"

    extra_fields = [
        "read_sequence_type", "read_consensus_method", "read_sequence_length",
        "declared_support_reads_consensus_input", "recovered_support_reads",
        "read_sequence_status", "read_sequence_reason", "read_sequence_id",
    ]
    catalog_fields = mapping_fields + extra_fields
    unresolved_fields = ["feature_id", "sample_id", "fusion_name", "nr_isoform_id", "reason"]
    sequence_id_by_key = {}
    counts = Counter()
    coverage = {}

    with gzip.open(catalog_path, "wt", encoding="utf-8", newline="") as catalog_handle, gzip.open(unresolved_path, "wt", encoding="utf-8", newline="") as unresolved_handle:
        catalog_writer = csv.DictWriter(catalog_handle, fieldnames=catalog_fields, delimiter="\t", lineterminator="\n")
        unresolved_writer = csv.DictWriter(unresolved_handle, fieldnames=unresolved_fields, delimiter="\t", lineterminator="\n")
        catalog_writer.writeheader()
        unresolved_writer.writeheader()
        for ordinal, (key, mapping) in enumerate(mapping_by_key.items(), 1):
            feature = coverage.setdefault(mapping["feature_id"], {
                "feature_id": mapping["feature_id"], "fusion_name": mapping["fusion_name"],
                "breakpoint_id": mapping["breakpoint_id"], "splice_type": mapping["splice_type"],
                "internal_junction_chain": mapping["internal_junction_chain"],
                "hc_sample_calls": 0, "multi_read_consensus_count": 0,
                "single_read_sequence_count": 0, "failed_sequence_count": 0,
                "samples_with_sequence": set(),
            })
            feature["hc_sample_calls"] += 1
            audit = linked.get(key)
            if audit is None:
                counts["missing_consensus_audit"] += 1
                feature["failed_sequence_count"] += 1
                unresolved_writer.writerow({
                    "feature_id": mapping["feature_id"], "sample_id": mapping["sample_id"],
                    "fusion_name": mapping["fusion_name"], "nr_isoform_id": mapping["nr_isoform_id"],
                    "reason": "MISSING_CONSENSUS_AUDIT",
                })
                continue
            sequence_id = f"PCFRIA_HC_READSEQ_{ordinal:08d}"
            row = dict(mapping)
            row.update({
                "read_sequence_type": audit["sequence_type"],
                "read_consensus_method": audit["consensus_method"],
                "read_sequence_length": audit["sequence_length"],
                "declared_support_reads_consensus_input": audit["declared_support_reads"],
                "recovered_support_reads": audit["recovered_support_reads"],
                "read_sequence_status": audit["status"],
                "read_sequence_reason": audit["reason"],
                "read_sequence_id": sequence_id if audit["status"] == "PASS" else "",
            })
            catalog_writer.writerow(row)
            counts["catalog_rows"] += 1
            counts[f"status_{audit['status']}"] += 1
            counts[f"type_{audit['sequence_type']}"] += 1
            if audit["status"] == "PASS":
                sequence_id_by_key[key] = sequence_id
                feature["samples_with_sequence"].add(mapping["sample_id"])
                if audit["sequence_type"] == "READ_CONSENSUS":
                    feature["multi_read_consensus_count"] += 1
                elif audit["sequence_type"] == "SINGLE_READ":
                    feature["single_read_sequence_count"] += 1
            else:
                feature["failed_sequence_count"] += 1
                unresolved_writer.writerow({
                    "feature_id": mapping["feature_id"], "sample_id": mapping["sample_id"],
                    "fusion_name": mapping["fusion_name"], "nr_isoform_id": mapping["nr_isoform_id"],
                    "reason": audit["reason"],
                })

    coverage_fields = [
        "feature_id", "fusion_name", "breakpoint_id", "splice_type",
        "internal_junction_chain", "hc_sample_calls", "samples_with_sequence",
        "multi_read_consensus_count", "single_read_sequence_count",
        "failed_sequence_count", "preferred_sequence_evidence",
    ]
    with gzip.open(coverage_path, "wt", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=coverage_fields, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for feature in coverage.values():
            feature = dict(feature)
            feature["samples_with_sequence"] = len(feature["samples_with_sequence"])
            feature["preferred_sequence_evidence"] = (
                "MULTI_READ_CONSENSUS" if feature["multi_read_consensus_count"] else
                "SINGLE_READ_ONLY" if feature["single_read_sequence_count"] else
                "NO_SEQUENCE"
            )
            writer.writerow(feature)

    found_keys = set()
    fasta_handles = {
        "ALL": gzip.open(all_fasta_path, "wt", encoding="utf-8", newline=""),
        "READ_CONSENSUS": gzip.open(consensus_fasta_path, "wt", encoding="utf-8", newline=""),
        "SINGLE_READ": gzip.open(singleton_fasta_path, "wt", encoding="utf-8", newline=""),
    }
    try:
        for source_header, sequence in fasta_records(args.consensus_fasta):
            key = fasta_key(source_header)
            sequence_id = sequence_id_by_key.get(key)
            if sequence_id is None:
                continue
            if key in found_keys:
                raise ValueError(f"Duplicate source FASTA key: {key}")
            found_keys.add(key)
            mapping, audit = mapping_by_key[key], linked[key]
            header = (
                f">{sequence_id} sample={key[0]} nr_isoform={key[1]} "
                f"fusion={mapping['fusion_name']} feature_id={mapping['feature_id']} "
                f"type={audit['sequence_type']} support_reads={audit['recovered_support_reads']} "
                f"consensus_method={audit['consensus_method']}"
            )
            for target in (fasta_handles["ALL"], fasta_handles[audit["sequence_type"]]):
                target.write(header + "\n")
                write_wrapped(target, sequence)
            counts["fasta_records"] += 1
            counts[f"fasta_{audit['sequence_type']}"] += 1
    finally:
        for handle in fasta_handles.values():
            handle.close()

    missing_fasta_keys = set(sequence_id_by_key) - found_keys
    if missing_fasta_keys:
        raise RuntimeError(f"PASS audit records missing from source FASTA: {len(missing_fasta_keys)}")

    summary = {
        "hc_sample_isoform_mappings": len(mapping_by_key),
        "hc_calls_with_consensus_audit": len(linked),
        "hc_calls_missing_consensus_audit": counts["missing_consensus_audit"],
        "hc_read_consensus": counts["type_READ_CONSENSUS"],
        "hc_single_read": counts["type_SINGLE_READ"],
        "hc_sequence_failed": counts["status_FAILED"],
        "hc_sequences_written": counts["fasta_records"],
        "multi_read_consensus_written": counts["fasta_READ_CONSENSUS"],
        "single_read_sequences_written": counts["fasta_SINGLE_READ"],
        "hc_unique_isoforms": len(coverage),
        "hc_isoforms_with_multi_read_consensus": sum(row["multi_read_consensus_count"] > 0 for row in coverage.values()),
        "hc_isoforms_with_single_read_only": sum(row["multi_read_consensus_count"] == 0 and row["single_read_sequence_count"] > 0 for row in coverage.values()),
        "hc_isoforms_without_read_derived_sequence": sum(row["multi_read_consensus_count"] == 0 and row["single_read_sequence_count"] == 0 for row in coverage.values()),
        "association_rule": "exact internal-junction-chain HC-to-NR mapping, followed by unique (sample_id, nr_isoform_id) join",
        "hc_mapping": str(args.hc_mapping),
        "consensus_audit": str(args.consensus_audit),
        "consensus_fasta": str(args.consensus_fasta),
    }
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
