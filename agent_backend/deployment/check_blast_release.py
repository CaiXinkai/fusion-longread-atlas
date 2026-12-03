#!/usr/bin/env python3
"""Run a non-sensitive smoke query against a candidate FileDB BLAST release."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--blastn", type=Path, required=True)
    parser.add_argument("--query-fasta", type=Path, required=True)
    args = parser.parse_args()

    os.environ["FUSION_BLAST_DB"] = str(args.db.resolve())
    os.environ["FUSION_BLAST_MANIFEST"] = str(args.manifest.resolve())
    os.environ["FUSION_BLASTN"] = str(args.blastn.resolve())
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import blast_service

    query = blast_service.normalize_query(args.query_fasta.read_text(encoding="ascii"))
    started = time.perf_counter()
    manifest = blast_service.load_manifest()
    manifest_seconds = time.perf_counter() - started
    started = time.perf_counter()
    hits = blast_service._run_blast(query, 20, manifest)
    search_seconds = time.perf_counter() - started
    if not hits:
        raise SystemExit("Smoke query returned no BLAST hits.")
    first = hits[0]
    print(json.dumps({
        "ready": True,
        "release_id": manifest["release_id"],
        "sequence_count": manifest["sequence_count"],
        "query_length": len(query),
        "hit_count": len(hits),
        "top_subject_id": first["subject_id"],
        "top_sequence_id": first.get("sequence_id"),
        "top_identity": first["identity"],
        "top_query_coverage": first["query_coverage"],
        "manifest_seconds": round(manifest_seconds, 3),
        "search_seconds": round(search_seconds, 3),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
