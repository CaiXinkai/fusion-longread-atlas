#!/usr/bin/env python3
"""Import the final best-available sequence for each HC fusion isoform."""
from __future__ import annotations

import argparse
import csv
import gzip
import sqlite3
from pathlib import Path


def fasta(path: Path):
    with gzip.open(path, "rt", encoding="ascii", errors="replace") as handle:
        header, parts = None, []
        for line in handle:
            line = line.strip()
            if line.startswith(">"):
                if header is not None:
                    yield header, "".join(parts)
                header, parts = line[1:], []
            elif header is not None:
                parts.append(line)
        if header is not None:
            yield header, "".join(parts)


def parse_header(header: str):
    feature_id, tail = header.split("|sample=", 1)
    values = {"feature_id": feature_id.removeprefix("feature_id=")}
    for token in ("sample=" + tail).split("|"):
        if "=" in token:
            key, value = token.split("=", 1)
            values[key] = value
    return values


def integer(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default="analysis/database/fusion_longread_core.sqlite")
    parser.add_argument("--sequence-dir", default="analysis_WithoutNormalSample/result/fusion_isoform_sequences_final")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    database = (root / args.database).resolve()
    source = (root / args.sequence_dir).resolve()
    fasta_path = source / "fusion_isoform_sequences.best_available_unique.fa.gz"
    audit_path = source / "fusion_isoform_sequence_audit.tsv.gz"
    if not fasta_path.is_file() or not audit_path.is_file():
        raise FileNotFoundError(f"Final sequence outputs are incomplete: {source}")

    csv.field_size_limit(100_000_000)
    audit = {}
    with gzip.open(audit_path, "rt", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            if row.get("sequence_available", "").upper() != "TRUE":
                continue
            key = (row["feature_id"], row["sample_id"], row["nr_isoform_id"], row["sequence_class"])
            audit[key] = row

    connection = sqlite3.connect(database)
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("DROP TABLE IF EXISTS isoform_sequence")
    connection.execute("""CREATE TABLE isoform_sequence (
        isoform_id TEXT PRIMARY KEY REFERENCES isoform(isoform_id) ON DELETE CASCADE,
        sequence_id TEXT NOT NULL UNIQUE,
        sample_id TEXT NOT NULL REFERENCES sample(sample_id),
        nr_isoform_id TEXT NOT NULL,
        sequence_type TEXT NOT NULL,
        sequence_class TEXT NOT NULL,
        sequence_source TEXT NOT NULL,
        support_reads INTEGER NOT NULL,
        sequence_length INTEGER NOT NULL,
        breakpoint_offset INTEGER,
        breakpoint_mapping_method TEXT NOT NULL,
        left_transcript_id TEXT,
        right_transcript_id TEXT,
        five_prime_completion TEXT,
        three_prime_completion TEXT,
        transcript_pair_selection_method TEXT,
        association_rule TEXT,
        sequence TEXT NOT NULL
    )""")
    sample_support = dict(connection.execute(
        "SELECT isoform_id || char(9) || sample_id, sample_support_reads FROM isoform_sample_call"
    ))

    inserted = reference = read_derived = located = 0
    missing_isoforms = []
    for number, (header, sequence) in enumerate(fasta(fasta_path), 1):
        meta = parse_header(header)
        feature_id = meta["feature_id"]
        if not connection.execute("SELECT 1 FROM isoform WHERE isoform_id=?", (feature_id,)).fetchone():
            missing_isoforms.append(feature_id)
            continue
        key = (feature_id, meta.get("sample", ""), meta.get("nr", ""), meta.get("class", ""))
        row = audit.get(key, {})
        offset = integer(meta.get("junction_offset"))
        sequence_class = meta.get("class", row.get("sequence_class", ""))
        is_reference = sequence_class in {"REFERENCE_COMPLETED_FULL_LENGTH", "AMBIGUOUS_REFERENCE_COMPLETION"}
        sequence_type = "REFERENCE_GUIDED_FULL_LENGTH" if is_reference else "READ_DERIVED"
        mapping = row.get("junction_offset_status") or ("RESOLVED" if offset else "UNRESOLVED")
        support = sample_support.get(feature_id + "\t" + meta.get("sample", ""), 0)
        connection.execute("INSERT INTO isoform_sequence VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            feature_id, f"finalseq{number:06d}", meta.get("sample", ""), meta.get("nr", ""),
            sequence_type, sequence_class, row.get("sequence_source", ""), support,
            len(sequence), offset, mapping, meta.get("left_tx") or row.get("left_transcript_id"),
            meta.get("right_tx") or row.get("right_transcript_id"), row.get("five_prime_completion", ""),
            row.get("three_prime_completion", ""), row.get("transcript_pair_selection_method", ""),
            row.get("association_rule", ""), sequence.upper(),
        ))
        inserted += 1
        reference += int(is_reference)
        read_derived += int(not is_reference)
        located += int(offset is not None and 0 < offset < len(sequence))

    connection.execute("CREATE INDEX IF NOT EXISTS idx_isoform_sequence_sample ON isoform_sequence(sample_id)")
    connection.commit()
    total_isoforms = connection.execute("SELECT COUNT(*) FROM isoform").fetchone()[0]
    connection.close()
    if missing_isoforms:
        print(f"Warning: {len(missing_isoforms):,} FASTA feature IDs were absent from the database")
    print(f"Imported final unique isoform sequences: {inserted:,}/{total_isoforms:,}")
    print(f"Reference-guided full-length: {reference:,}")
    print(f"Read-derived fallback: {read_derived:,}")
    print(f"Resolved sequence junction offsets: {located:,}")
    print(f"Isoforms without a publishable standardized sequence: {total_isoforms - inserted:,}")


if __name__ == "__main__":
    main()
