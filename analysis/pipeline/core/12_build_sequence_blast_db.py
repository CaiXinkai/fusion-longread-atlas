#!/usr/bin/env python3
"""Build the version-bound BLAST+ nucleotide database consumed by the API."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def build(source: Path, output: Path, release_id: str, makeblastdb: str) -> None:
    shard_paths = sorted(source.glob("[0-9][0-9].json"))
    if not shard_paths:
        raise SystemExit(f"No sequence shards found under {source}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="fusion-blast-", dir=output.parent) as raw_tmp:
        tmp = Path(raw_tmp)
        fasta = tmp / "fusion_isoforms.fna"
        subjects = {}
        with fasta.open("w", encoding="ascii", newline="\n") as handle:
            for shard in shard_paths:
                for row in json.loads(shard.read_text(encoding="utf-8")):
                    bases = str(row.get("bases", "")).upper()
                    if not bases or set(bases) - set("ACGTN"):
                        continue
                    sid = f"seq_{len(subjects) + 1:08d}"
                    subjects[sid] = {"isoform_id": row.get("id"), "sequence_id": row.get("sequenceId"),
                                     "pair_id": row.get("pairId"), "fusion": row.get("fusion")}
                    handle.write(f">{sid}\n")
                    for offset in range(0, len(bases), 80):
                        handle.write(bases[offset:offset + 80] + "\n")
        prefix = tmp / "fusion_isoforms"
        subprocess.run([makeblastdb, "-in", str(fasta), "-dbtype", "nucl", "-parse_seqids",
                        "-out", str(prefix), "-title", f"FileDB fusion isoforms {release_id}"], check=True)
        database_files = sorted(p.name for p in tmp.glob("fusion_isoforms.*") if p != fasta)
        manifest = {"schema_version": 1, "database_type": "nucl", "release_id": release_id,
                    "built_at": dt.datetime.now(dt.timezone.utc).isoformat(), "sequence_count": len(subjects),
                    "database_files": database_files,
                    "source": {"directory": str(source), "shards": {p.name: sha256(p) for p in shard_paths}},
                    "subjects": subjects}
        (tmp / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        if output.exists():
            raise SystemExit(f"Refusing to overwrite existing release directory: {output}")
        shutil.move(str(tmp), str(output))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=Path("docs/data/sequence-tools"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--release-id", required=True)
    parser.add_argument("--makeblastdb", default="makeblastdb")
    args = parser.parse_args()
    build(args.source.resolve(), args.output.resolve(), args.release_id, args.makeblastdb)
