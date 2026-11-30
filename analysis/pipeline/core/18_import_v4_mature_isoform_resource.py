#!/usr/bin/env python3
"""Replace legacy isoform sequences with the V4 read-supported resource.

Every global HC isoform receives a reconstruction-status annotation.  Sequence
objects are inserted only for the V4 best representative of isoforms with an
accepted read-supported projection.  The full-length label is an annotation,
not a requirement for sequence import or downstream ORF prediction.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


SOURCE_ID = "v4_mature_fusion_isoform_reconstruction_2026_11_30"


def open_text(path: Path):
    return gzip.open(path, "rt", encoding="utf-8", newline="") if path.suffix == ".gz" else path.open("r", encoding="utf-8", newline="")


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


def fields(header: str):
    return {key: value for item in header.split("|") if "=" in item for key, value in [item.split("=", 1)]}


def fasta_feature_id(header: str) -> str:
    """Extract the leading feature_id without splitting a fusion's splice chain.

    feature_id is deliberately the first field in the bundle FASTA header.  It
    may itself contain ``|`` (for example, fusion breakpoint/chain metadata),
    so the generic pipe-delimited parser is not valid for this field.
    """
    match = re.match(r"^feature_id=(.*?)\|sequence_available=", header)
    return match.group(1) if match else ""


def integer(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def digest(path: Path):
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--resource", type=Path, required=True)
    parser.add_argument("--fasta", type=Path, required=True)
    args = parser.parse_args()
    if not args.database.is_file() or not args.resource.is_file() or not args.fasta.is_file():
        raise FileNotFoundError("Database, resource TSV, and FASTA are all required")
    with open_text(args.resource) as handle:
        resource = {row["feature_id"]: row for row in csv.DictReader(handle, delimiter="\t")}
    sequences = {}
    for header, sequence in fasta(args.fasta):
        metadata = fields(header)
        feature_id = fasta_feature_id(header)
        if not feature_id or feature_id not in resource:
            raise ValueError(f"FASTA feature is absent from resource TSV: {feature_id!r}")
        if resource[feature_id]["sequence_available"] != "YES":
            raise ValueError(f"FASTA supplied for sequence-unavailable isoform: {feature_id}")
        sequences[feature_id] = (metadata, sequence.upper())
    expected = {feature for feature, row in resource.items() if row["sequence_available"] == "YES"}
    if expected != set(sequences):
        raise ValueError(f"FASTA/resource mismatch: expected {len(expected)}, received {len(sequences)}")

    imported_at = datetime.now(timezone.utc).isoformat()
    connection = sqlite3.connect(args.database)
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        known = {row[0] for row in connection.execute("SELECT isoform_id FROM isoform")}
        unknown = set(resource) - known
        if unknown:
            raise ValueError(f"Resource contains {len(unknown)} unknown database isoform IDs")
        if known - set(resource):
            raise ValueError(f"Resource lacks {len(known - set(resource))} database isoform IDs")
        with connection:
            connection.execute("DROP TABLE IF EXISTS isoform_sequence")
            connection.execute("DROP TABLE IF EXISTS sequence_object")
            connection.execute("""CREATE TABLE sequence_object (
                sequence_id TEXT PRIMARY KEY, sequence_sha256 TEXT NOT NULL UNIQUE,
                sequence_length INTEGER NOT NULL CHECK (sequence_length >= 1), sequence TEXT NOT NULL)""")
            connection.execute("""CREATE TABLE isoform_sequence (
                isoform_id TEXT PRIMARY KEY REFERENCES isoform(isoform_id) ON DELETE CASCADE,
                sequence_id TEXT NOT NULL REFERENCES sequence_object(sequence_id),
                sample_id TEXT REFERENCES sample(sample_id), nr_isoform_id TEXT,
                sequence_type TEXT NOT NULL CHECK (sequence_type IN ('REFERENCE_GUIDED_FULL_LENGTH','READ_DERIVED')),
                sequence_class TEXT NOT NULL, sequence_source TEXT NOT NULL,
                support_reads INTEGER NOT NULL CHECK (support_reads >= 1), breakpoint_offset INTEGER,
                breakpoint_mapping_method TEXT NOT NULL, rna_fusion_junction TEXT,
                rna_junction_relationship TEXT, original_partner_order TEXT,
                orientation_normalized INTEGER CHECK (orientation_normalized IN (0,1)),
                sequence_equivalence_class TEXT, sequence_equivalence_group_size INTEGER NOT NULL,
                sequence_review_status TEXT, left_transcript_id TEXT, right_transcript_id TEXT,
                five_prime_completion TEXT, three_prime_completion TEXT,
                transcript_pair_selection_method TEXT, association_rule TEXT)""")
            object_rows, mapping_rows, seen = [], [], {}
            for feature_id, (meta, sequence) in sorted(sequences.items()):
                sha = hashlib.sha256(sequence.encode()).hexdigest()
                sequence_id = f"v4seq_{sha[:24]}"
                if sequence_id not in seen:
                    seen[sequence_id] = sequence
                    object_rows.append((sequence_id, sha, len(sequence), sequence))
                row = resource[feature_id]
                mapping_rows.append((
                    feature_id, sequence_id, row["selected_sample_id"], row["selected_nr_isoform_id"],
                    "READ_DERIVED", row["sequence_class"], "V4_READ_SUPPORTED_REFERENCE_PROJECTED",
                    max(1, integer(row["selected_support_reads"], 1)), integer(row["junction_offset_0based_boundary"], None),
                    "GENOMIC_EXON_CHAIN_PROJECTION", None, None, None, None, None, 1,
                    "V4_REPRESENTATIVE", None, None, None, None, "BEST_V4_REPRESENTATIVE",
                    "V4_BEST_ACROSS_SAMPLES"))
            connection.executemany("INSERT INTO sequence_object VALUES (?,?,?,?)", object_rows)
            connection.executemany("""INSERT INTO isoform_sequence VALUES
                (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", mapping_rows)
            connection.execute("CREATE INDEX idx_isoform_sequence_sample ON isoform_sequence(sample_id)")
            connection.execute("CREATE INDEX idx_isoform_sequence_object ON isoform_sequence(sequence_id)")
            connection.execute(
                "INSERT INTO annotation_source VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(source_id) DO UPDATE SET source_version=excluded.source_version,retrieved_at=excluded.retrieved_at,source_checksum_sha256=excluded.source_checksum_sha256,citation=excluded.citation",
                (SOURCE_ID, "V4 raw-read mature fusion isoform reconstruction", "V4 / terminal audit 50 bp", None, None, imported_at, digest(args.resource), "minimap2 genomic exon-chain projection; GENCODE v44 terminal audit"))
            connection.execute("DELETE FROM entity_annotation WHERE source_id=?", (SOURCE_ID,))
            annotations = []
            for feature_id, row in resource.items():
                status = {
                    "sequence_available": row["sequence_available"] == "YES",
                    "sequence_class": row["sequence_class"] or None,
                    "selected_sample_id": row["selected_sample_id"] or None,
                }
                full_length = {
                    "annotation_supported_full_length": row["annotation_supported_full_length"] == "YES",
                    "supporting_sample_count": integer(row["full_length_supporting_sample_count"]),
                    "supporting_samples": [x for x in row["full_length_supporting_samples"].split(";") if x],
                    "definition": "same clean fusion-junction-spanning read reaches GENCODE v44 parent termini within 50 bp and has same-parent-transcript CDS consistency",
                }
                annotations.extend([
                    (SOURCE_ID, "isoform", feature_id, "mature_rna_sequence_status", json.dumps(status, separators=(",", ":")), "COMPUTATIONAL", feature_id, imported_at),
                    (SOURCE_ID, "isoform", feature_id, "annotation_supported_full_length", json.dumps(full_length, separators=(",", ":")), "COMPUTATIONAL", feature_id, imported_at),
                ])
            connection.executemany(
                """INSERT INTO entity_annotation
                   (source_id,entity_type,entity_id,annotation_type,annotation_value,
                    evidence_level,source_record_id,imported_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                annotations,
            )
            violations = connection.execute("PRAGMA foreign_key_check").fetchall()
            if violations:
                raise RuntimeError(f"Foreign-key violations after import: {violations[:3]}")
        print(json.dumps({"global_isoforms": len(resource), "sequence_available": len(sequences), "unique_sequences": len(seen), "annotation_supported_full_length": sum(row["annotation_supported_full_length"] == "YES" for row in resource.values())}))
    finally:
        connection.close()


if __name__ == "__main__":
    main()
