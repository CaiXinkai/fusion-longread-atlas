#!/usr/bin/env python3
"""Atomically copy one immutable core SQLite release to local fast storage.

Unlike the semantic aggregate cache, this is a full byte-for-byte read-only
snapshot used by ordinary Atlas endpoints.  The source is never modified.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path


def release_identity(database: Path) -> tuple[str, str, str] | None:
    if not database.is_file():
        return None
    uri = f"file:{database.resolve().as_posix()}?mode=ro&immutable=1"
    try:
        with sqlite3.connect(uri, uri=True, timeout=5.0) as db:
            row = db.execute(
                "SELECT run_id,schema_version,source_fingerprint "
                "FROM pipeline_run ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
    except sqlite3.DatabaseError:
        return None
    if not row or any(value is None for value in row):
        return None
    return tuple(str(value) for value in row)


def current(source: Path, output: Path) -> bool:
    return bool(output.is_file() and release_identity(source) == release_identity(output))


def build(source: Path, output: Path) -> None:
    source, output = source.resolve(), output.resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    output.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{output.name}.", suffix=".tmp", dir=output.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle, source.open("rb") as input_handle:
            shutil.copyfileobj(input_handle, handle, length=8 * 1024 * 1024)
            handle.flush()
            os.fsync(handle.fileno())
        if release_identity(source) != release_identity(temporary):
            raise RuntimeError("Copied snapshot release identity does not match source")
        os.chmod(temporary, 0o600)
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--if-stale", action="store_true")
    args = parser.parse_args()
    if args.if_stale and current(args.source, args.output):
        print(f"Local core snapshot is current: {args.output.resolve()}")
        return 0
    build(args.source, args.output)
    print(f"Created local core snapshot: {args.output.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
