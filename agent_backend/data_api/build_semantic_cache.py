#!/usr/bin/env python3
"""Build a compact, local, read-only cache for reviewed semantic aggregates.

The cache deliberately contains only the fields exposed by the semantic
catalog.  It is derived from one immutable core release and must be rebuilt
whenever that release changes.  It contains no sequence or source-file paths.
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import tempfile
from pathlib import Path


TABLES = {
    "pipeline_run": "run_id,created_at,schema_version,source_fingerprint",
    "sample": "sample_id,cohort,cell_line,cancer,project,platform,mapped_reads",
    "gene_pair_sample_call": "sample_id,gene_pair_id,sample_support_reads",
    "breakpoint_sample_call": "sample_id,breakpoint_id,sample_support_reads",
    "isoform_sample_call": "sample_id,isoform_id,sample_support_reads",
    "isoform": "isoform_id,splice_type",
}

INDEXES = (
    # Preserve the reviewed core-index names: semantic_aggregate explicitly
    # chooses these indexes to keep the join order stable on the remote core.
    "CREATE INDEX idx_gp_call_sample ON gene_pair_sample_call(sample_id)",
    "CREATE INDEX idx_bp_call_sample ON breakpoint_sample_call(sample_id)",
    "CREATE INDEX idx_iso_call_sample ON isoform_sample_call(sample_id)",
    "CREATE INDEX idx_sample_cohort_cancer ON sample(cohort,cancer)",
)


def build(source: Path, output: Path) -> None:
    source = source.resolve()
    output = output.resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    output.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{output.name}.", suffix=".tmp", dir=output.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        db = sqlite3.connect(temporary)
        try:
            # The source is never written: only CREATE ... AS SELECT reads
            # from this attached database.  Use its native absolute path here
            # because SQLite ATTACH URI parsing differs across platforms.
            db.execute("ATTACH DATABASE ? AS source", (str(source),))
            for table, columns in TABLES.items():
                db.execute(f"CREATE TABLE {table} AS SELECT {columns} FROM source.{table}")
            for statement in INDEXES:
                db.execute(statement)
            db.execute("ANALYZE")
            db.commit()
        finally:
            db.close()
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)


def release_identity(database: Path) -> tuple[str, str, str] | None:
    """Return the fields that bind a cache to one immutable core release."""
    if not database.is_file():
        return None
    uri = f"file:{database.resolve().as_posix()}?mode=ro&immutable=1"
    try:
        with sqlite3.connect(uri, uri=True, timeout=2.0) as db:
            row = db.execute(
                "SELECT run_id,schema_version,source_fingerprint "
                "FROM pipeline_run ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
    except sqlite3.DatabaseError:
        return None
    if not row or any(value is None for value in row):
        return None
    return tuple(str(value) for value in row)


def cache_is_current(source: Path, output: Path) -> bool:
    return bool(output.is_file() and release_identity(source) == release_identity(output))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--if-stale", action="store_true",
        help="Skip the atomic rebuild when output already matches source release.",
    )
    args = parser.parse_args()
    if args.if_stale and cache_is_current(args.source, args.output):
        print(f"Semantic aggregate cache is current: {args.output.resolve()}")
        return 0
    build(args.source, args.output)
    print(f"Created semantic aggregate cache: {args.output.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
