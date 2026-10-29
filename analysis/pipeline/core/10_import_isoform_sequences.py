#!/usr/bin/env python3
"""Import one reconstructed sequence for every global HC fusion isoform."""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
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
    if "|entity=GLOBAL_HC_ISOFORM" in header:
        feature_id, tail = header.split("|entity=GLOBAL_HC_ISOFORM", 1)
        values = {"feature_id": feature_id, "entity": "GLOBAL_HC_ISOFORM"}
        for token in tail.lstrip("|").split("|"):
            if "=" in token:
                key, value = token.split("=", 1)
                values[key] = value
        return values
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
    parser.add_argument("--sequence-dir", default="analysis_WithoutNormalSample/result/global_fusion_isoform_sequences_v4")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[3]
    database = (root / args.database).resolve()
    source = (root / args.sequence_dir).resolve()
    fasta_path = source / "global_hc_isoform_reference_sequences.fa.gz"
    audit_path = source / "global_hc_isoform_reference_sequences.audit.tsv.gz"
    equivalence_path = source / "global_hc_isoform_sequence_equivalence.tsv.gz"
    if not fasta_path.is_file() or not audit_path.is_file() or not equivalence_path.is_file():
        raise FileNotFoundError(f"Final sequence outputs are incomplete: {source}")

    csv.field_size_limit(100_000_000)
    audit = {}
    with gzip.open(audit_path, "rt", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            if row.get("status", "PASS").upper() != "PASS":
                continue
            audit[row["feature_id"]] = row

    equivalence = {}
    with gzip.open(equivalence_path, "rt", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            equivalence[row["feature_id"]] = row

    connection = sqlite3.connect(database)
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("DROP TABLE IF EXISTS isoform_sequence")
    connection.execute("DROP TABLE IF EXISTS sequence_object")
    connection.execute("""CREATE TABLE sequence_object (
        sequence_id TEXT PRIMARY KEY,
        sequence_sha256 TEXT NOT NULL UNIQUE,
        sequence_length INTEGER NOT NULL CHECK (sequence_length >= 1),
        sequence TEXT NOT NULL
    )""")
    connection.execute("""CREATE TABLE isoform_sequence (
        isoform_id TEXT PRIMARY KEY REFERENCES isoform(isoform_id) ON DELETE CASCADE,
        sequence_id TEXT NOT NULL REFERENCES sequence_object(sequence_id),
        sample_id TEXT REFERENCES sample(sample_id),
        nr_isoform_id TEXT,
        sequence_type TEXT NOT NULL,
        sequence_class TEXT NOT NULL,
        sequence_source TEXT NOT NULL,
        support_reads INTEGER NOT NULL,
        breakpoint_offset INTEGER,
        breakpoint_mapping_method TEXT NOT NULL,
        rna_fusion_junction TEXT,
        rna_junction_relationship TEXT,
        original_partner_order TEXT,
        orientation_normalized INTEGER,
        sequence_equivalence_class TEXT,
        sequence_equivalence_group_size INTEGER NOT NULL,
        sequence_review_status TEXT,
        left_transcript_id TEXT,
        right_transcript_id TEXT,
        five_prime_completion TEXT,
        three_prime_completion TEXT,
        transcript_pair_selection_method TEXT,
        association_rule TEXT
    )""")
    inserted = reference = read_derived = located = 0
    sequence_objects = {}
    missing_isoforms = []
    mapping_rows = []
    for number, (header, sequence) in enumerate(fasta(fasta_path), 1):
        meta = parse_header(header)
        feature_id = meta["feature_id"]
        if not connection.execute("SELECT 1 FROM isoform WHERE isoform_id=?", (feature_id,)).fetchone():
            missing_isoforms.append(feature_id)
            continue
        row = audit.get(feature_id, {})
        eq = equivalence.get(feature_id)
        if eq is None:
            missing_isoforms.append(feature_id)
            continue
        offset = integer(meta.get("junction_offset"))
        sequence_class = meta.get("class", row.get("sequence_class", ""))
        is_reference = True
        sequence_type = "REFERENCE_GUIDED_FULL_LENGTH"
        mapping = row.get("local_breakpoint_method") or ("RESOLVED" if offset else "UNRESOLVED")
        support = integer(meta.get("total_support_reads")) or integer(row.get("total_support_reads")) or 1
        digest = hashlib.sha256(sequence.upper().encode()).hexdigest()
        if digest != eq.get("sequence_sha256"):
            raise RuntimeError(f"Sequence digest mismatch for {feature_id}")
        sequence_id = eq["sequence_equivalence_id"]
        previous = sequence_objects.get(sequence_id)
        if previous is not None and previous != sequence.upper():
            raise RuntimeError(f"Non-identical sequences assigned to {sequence_id}")
        sequence_objects[sequence_id] = sequence.upper()
        mapping_rows.append((
            feature_id, sequence_id, None, None,
            sequence_type, sequence_class, "GLOBAL_HC_CHAIN_PROJECTION", support,
            offset, mapping, meta.get("rna_fusion_junction") or row.get("rna_fusion_junction", ""),
            row.get("rna_junction_relationship_to_structural_breakpoint", ""),
            row.get("original_partner_order", ""),
            1 if row.get("orientation_normalized_to_left_to_right", "").upper() == "TRUE" else 0,
            eq.get("equivalence_class", ""), integer(eq.get("equivalence_group_size")) or 1,
            eq.get("review_status", ""), "", "", "", "",
            "GLOBAL_ISOFORM_ENTITY", "DIRECT_STEP01_LOCAL_BREAKPOINT",
        ))
        inserted += 1
        reference += int(is_reference)
        read_derived += int(not is_reference)
        located += int(offset is not None and 0 < offset < len(sequence))

    # Parent sequence objects must exist before their isoform mappings while
    # SQLite foreign-key enforcement is enabled.
    connection.executemany(
        "INSERT INTO sequence_object VALUES (?,?,?,?)",
        [(sequence_id, hashlib.sha256(sequence.encode()).hexdigest(), len(sequence), sequence)
         for sequence_id, sequence in sorted(sequence_objects.items())]
    )
    connection.executemany("""INSERT INTO isoform_sequence (
            isoform_id,sequence_id,sample_id,nr_isoform_id,sequence_type,sequence_class,
            sequence_source,support_reads,breakpoint_offset,breakpoint_mapping_method,
            rna_fusion_junction,rna_junction_relationship,original_partner_order,
            orientation_normalized,sequence_equivalence_class,
            sequence_equivalence_group_size,sequence_review_status,left_transcript_id,
            right_transcript_id,five_prime_completion,three_prime_completion,
            transcript_pair_selection_method,association_rule
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", mapping_rows)
    connection.execute("CREATE INDEX IF NOT EXISTS idx_isoform_sequence_sample ON isoform_sequence(sample_id)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_isoform_sequence_object ON isoform_sequence(sequence_id)")
    connection.commit()
    total_isoforms = connection.execute("SELECT COUNT(*) FROM isoform").fetchone()[0]
    connection.close()
    if missing_isoforms:
        print(f"Warning: {len(missing_isoforms):,} FASTA feature IDs were absent from the database")
    print(f"Imported final unique isoform sequences: {inserted:,}/{total_isoforms:,}")
    print(f"Unique stored sequence objects: {len(sequence_objects):,}")
    print(f"Reference-guided full-length: {reference:,}")
    print(f"Read-derived fallback: {read_derived:,}")
    print(f"Resolved sequence junction offsets: {located:,}")
    print(f"Isoforms without a publishable standardized sequence: {total_isoforms - inserted:,}")


if __name__ == "__main__":
    main()
