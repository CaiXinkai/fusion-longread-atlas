#!/usr/bin/env python3
"""Import provenance-rich external annotations without changing core evidence."""
from __future__ import annotations

import argparse
import csv
import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


ENTITY_TABLES = {
    "gene_pair": ("gene_pair", "gene_pair_id"),
    "breakpoint": ("breakpoint", "breakpoint_id"),
    "isoform": ("isoform", "isoform_id"),
}
EVIDENCE_LEVELS = {"CURATED", "COMPUTATIONAL", "REPORTED", "UNKNOWN"}
REQUIRED_COLUMNS = {
    "entity_type", "entity_id", "annotation_type", "annotation_value",
    "evidence_level", "source_record_id",
}


def checksum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def entity_exists(db: sqlite3.Connection, entity_type: str, entity_id: str) -> bool:
    if entity_type == "gene":
        return db.execute(
            "SELECT 1 FROM gene_pair WHERE left_gene=? OR right_gene=? LIMIT 1",
            (entity_id, entity_id),
        ).fetchone() is not None
    table, column = ENTITY_TABLES[entity_type]
    return db.execute(f"SELECT 1 FROM {table} WHERE {column}=? LIMIT 1", (entity_id,)).fetchone() is not None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--source-id", required=True)
    parser.add_argument("--source-name", required=True)
    parser.add_argument("--source-version", required=True)
    parser.add_argument("--source-url", default="")
    parser.add_argument("--source-license", default="")
    parser.add_argument("--citation", default="")
    parser.add_argument("--retrieved-at", default="")
    args = parser.parse_args()

    if not args.database.is_file() or not args.input.is_file():
        raise FileNotFoundError("Database or annotation input does not exist")
    with args.input.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        missing = REQUIRED_COLUMNS - set(reader.fieldnames or ())
        if missing:
            raise ValueError(f"Missing annotation columns: {', '.join(sorted(missing))}")
        rows = [{key: str(value or "").strip() for key, value in row.items()} for row in reader]
    if not rows:
        print("No external annotation rows; source was not registered.")
        return 0

    imported_at = datetime.now(timezone.utc).isoformat()
    retrieved_at = args.retrieved_at or imported_at
    db = sqlite3.connect(args.database)
    try:
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            db.execute(
                "INSERT INTO annotation_source VALUES (?,?,?,?,?,?,?,?) "
                "ON CONFLICT(source_id) DO UPDATE SET source_name=excluded.source_name,"
                "source_version=excluded.source_version,source_url=excluded.source_url,"
                "source_license=excluded.source_license,retrieved_at=excluded.retrieved_at,"
                "source_checksum_sha256=excluded.source_checksum_sha256,citation=excluded.citation",
                (args.source_id, args.source_name, args.source_version, args.source_url or None,
                 args.source_license or None, retrieved_at, checksum(args.input), args.citation or None),
            )
            # One source_id represents one exact imported snapshot. Re-importing
            # replaces that snapshot transactionally instead of accumulating stale rows.
            db.execute("DELETE FROM entity_annotation WHERE source_id=?", (args.source_id,))
            inserted = 0
            for index, row in enumerate(rows, 2):
                entity_type = row["entity_type"]
                entity_id = row["entity_id"]
                level = row["evidence_level"].upper()
                if entity_type not in {"gene", *ENTITY_TABLES}:
                    raise ValueError(f"Line {index}: unsupported entity_type {entity_type!r}")
                if level not in EVIDENCE_LEVELS:
                    raise ValueError(f"Line {index}: unsupported evidence_level {level!r}")
                if not entity_id or not row["annotation_type"] or not row["annotation_value"]:
                    raise ValueError(f"Line {index}: annotation fields cannot be empty")
                if not entity_exists(db, entity_type, entity_id):
                    raise ValueError(f"Line {index}: unknown {entity_type} entity {entity_id!r}")
                db.execute(
                    "INSERT OR REPLACE INTO entity_annotation "
                    "(source_id,entity_type,entity_id,annotation_type,annotation_value,"
                    "evidence_level,source_record_id,imported_at) VALUES (?,?,?,?,?,?,?,?)",
                    (args.source_id, entity_type, entity_id, row["annotation_type"],
                     row["annotation_value"], level, row["source_record_id"], imported_at),
                )
                inserted += 1
        print(f"Imported {inserted} external annotations from {args.source_name} {args.source_version}.")
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
