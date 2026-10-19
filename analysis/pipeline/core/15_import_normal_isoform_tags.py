#!/usr/bin/env python3
"""Transactionally import long-read normal tags into the cancer SQLite DB."""
from __future__ import annotations

import argparse
import csv
import gzip
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def yes(value):
    return 1 if str(value).upper() == "TRUE" else 0


def integer(value):
    return int(value or 0)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--annotations", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--coordinate-tolerance", type=int, default=5)
    parser.add_argument("--no-backup", action="store_true")
    args = parser.parse_args()
    for path in (args.database, args.annotations, args.evidence):
        if not path.is_file():
            raise SystemExit(f"Missing input: {path}")

    if not args.no_backup:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = args.database.with_name(f"{args.database.stem}.pre-normal-tags-{stamp}{args.database.suffix}")
        shutil.copy2(args.database, backup)
        print(f"Backup: {backup}")

    annotated_at = datetime.now(timezone.utc).isoformat()
    method = "directed_gene_pair+both_breakpoints_le_5bp+same_splice_type+compatible_internal_chain"
    with gzip.open(args.annotations, "rt", encoding="utf-8", newline="") as handle:
        annotations = list(csv.DictReader(handle, delimiter="\t"))
    with gzip.open(args.evidence, "rt", encoding="utf-8", newline="") as handle:
        evidence = list(csv.DictReader(handle, delimiter="\t"))

    connection = sqlite3.connect(args.database)
    connection.execute("PRAGMA foreign_keys=ON")
    try:
        isoform_ids = {row[0] for row in connection.execute("SELECT isoform_id FROM isoform")}
        input_ids = {row["feature_id"] for row in annotations}
        if len(input_ids) != len(annotations):
            raise RuntimeError("Annotation input contains duplicate feature_id values")
        if input_ids != isoform_ids:
            raise RuntimeError(f"Annotation/database isoform mismatch: missing={len(isoform_ids-input_ids)}, extra={len(input_ids-isoform_ids)}")

        with connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS isoform_normal_annotation (
                    isoform_id TEXT PRIMARY KEY REFERENCES isoform(isoform_id) ON DELETE CASCADE,
                    normal_detected INTEGER NOT NULL CHECK (normal_detected IN (0,1)),
                    normal_match_level TEXT NOT NULL,
                    normal_gene_pair_detected INTEGER NOT NULL CHECK (normal_gene_pair_detected IN (0,1)),
                    normal_breakpoint_detected INTEGER NOT NULL CHECK (normal_breakpoint_detected IN (0,1)),
                    normal_chain_detected INTEGER NOT NULL CHECK (normal_chain_detected IN (0,1)),
                    normal_sample_count INTEGER NOT NULL CHECK (normal_sample_count >= 0),
                    normal_cell_type_count INTEGER NOT NULL CHECK (normal_cell_type_count >= 0),
                    normal_samples TEXT, normal_cell_types TEXT, normal_cancer_contexts TEXT,
                    normal_total_support_reads INTEGER NOT NULL CHECK (normal_total_support_reads >= 0),
                    normal_feature_ids TEXT, annotation_method TEXT NOT NULL,
                    coordinate_tolerance_bp INTEGER NOT NULL, annotated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS isoform_normal_match_evidence (
                    isoform_id TEXT NOT NULL REFERENCES isoform(isoform_id) ON DELETE CASCADE,
                    normal_feature_id TEXT NOT NULL, left_breakpoint_offset_bp INTEGER NOT NULL,
                    right_breakpoint_offset_bp INTEGER NOT NULL, chain_match_direction TEXT NOT NULL,
                    chain_relation TEXT NOT NULL, chain_max_offset_bp INTEGER NOT NULL,
                    matched_junction_count INTEGER NOT NULL, normal_samples TEXT,
                    normal_cell_lines TEXT, normal_support_reads INTEGER,
                    PRIMARY KEY (isoform_id, normal_feature_id)
                );
                CREATE INDEX IF NOT EXISTS idx_isoform_normal_detected ON isoform_normal_annotation(normal_detected);
                CREATE INDEX IF NOT EXISTS idx_isoform_normal_match_level ON isoform_normal_annotation(normal_match_level);
                DELETE FROM isoform_normal_match_evidence;
                DELETE FROM isoform_normal_annotation;
            """)
            connection.executemany("""INSERT INTO isoform_normal_annotation VALUES
                (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", [(
                row["feature_id"], yes(row["normal_detected"]), row["normal_match_level"],
                yes(row["normal_gene_pair_detected"]), yes(row["normal_breakpoint_detected"]),
                yes(row["normal_chain_detected"]), integer(row["normal_sample_count"]),
                integer(row["normal_cell_type_count"]), row["normal_samples"], row["normal_cell_types"],
                row["normal_cancer_contexts"], integer(row["normal_total_support_reads"]),
                row["normal_feature_ids"], method, args.coordinate_tolerance, annotated_at
            ) for row in annotations])
            connection.executemany("""INSERT INTO isoform_normal_match_evidence VALUES
                (?,?,?,?,?,?,?,?,?,?,?)""", [(
                row["cancer_feature_id"], row["normal_feature_id"],
                integer(row["left_breakpoint_offset_bp"]), integer(row["right_breakpoint_offset_bp"]),
                row["chain_match_direction"], row["chain_relation"], integer(row["chain_max_offset_bp"]),
                integer(row["matched_junction_count"]), row["normal_samples"],
                row["normal_cell_lines"], integer(row["normal_support_reads"])
            ) for row in evidence])

        total, detected = connection.execute(
            "SELECT COUNT(*), SUM(normal_detected) FROM isoform_normal_annotation").fetchone()
        evidence_n = connection.execute("SELECT COUNT(*) FROM isoform_normal_match_evidence").fetchone()[0]
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        if total != len(isoform_ids) or detected != 197 or integrity != "ok":
            raise RuntimeError(f"Post-import validation failed: total={total}, detected={detected}, integrity={integrity}")
        print(f"Imported tags: {total:,}; normal_detected: {detected:,}; evidence rows: {evidence_n:,}; integrity: {integrity}")
    finally:
        connection.close()


if __name__ == "__main__":
    main()
