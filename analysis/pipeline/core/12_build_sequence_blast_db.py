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


def reconstructed_rows(source: Path, catalog: Path):
    clusters = json.loads(catalog.read_text(encoding="utf-8"))
    expected = {row["id"]: row for row in clusters}
    found = {}
    for shard in sorted(source.glob("[0-9][0-9].json")):
        for rows in json.loads(shard.read_text(encoding="utf-8")).values():
            for row in rows:
                cluster = expected.get(row["isoformId"])
                if cluster and row["sampleId"] == cluster["sampleId"] and (
                    "SHA256:" + row["sequenceSha256"] == cluster["sequenceId"]
                ):
                    found[cluster["id"]] = {**cluster, "bases": row["sequence"]}
    if expected.keys() != found.keys():
        raise ValueError(f"Missing {len(expected.keys() - found.keys())} catalog representative sequences")
    return [found[key] for key in expected]


def build(source: Path, output: Path, release_id: str, makeblastdb: str, catalog: Path) -> None:
    shard_paths = sorted(source.glob("[0-9][0-9].json"))
    if not shard_paths:
        raise SystemExit(f"No sequence shards found under {source}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="fusion-blast-", dir=output.parent) as raw_tmp:
        tmp = Path(raw_tmp)
        fasta = tmp / "fusion_isoforms.fna"
        subjects = {}
        total_bases = 0
        input_record_count = 0
        duplicate_sequence_count = 0
        with fasta.open("w", encoding="ascii", newline="\n") as handle:
            for row in reconstructed_rows(source, catalog):
                input_record_count += 1
                bases = str(row.get("bases", "")).upper()
                if not bases or set(bases) - set("ACGTRYSWKMBDHVN"):
                    raise ValueError(f"Invalid nucleotide sequence for {row['id']}")
                sequence_id = str(row.get("sequenceId") or hashlib.sha256(bases.encode("ascii")).hexdigest())
                sid = f"seq_{len(subjects) + 1:08d}"
                subjects[sid] = {"sequence_id": sequence_id, "pair_id": row.get("pairId"),
                                 "fusion": row.get("fusion"), "isoform_id": row["id"],
                                 "sample_id": row["sampleId"]}
                total_bases += len(bases)
                handle.write(f">{sid}\n")
                for offset in range(0, len(bases), 80):
                    handle.write(bases[offset:offset + 80] + "\n")
        prefix = tmp / "fusion_isoforms"
        if not subjects:
            raise SystemExit("No valid nucleotide sequences were found in the published shards.")
        version = subprocess.run(
            [makeblastdb, "-version"], check=True, capture_output=True, text=True,
        ).stdout.splitlines()[0].strip()
        subprocess.run([makeblastdb, "-in", str(fasta), "-dbtype", "nucl", "-parse_seqids",
                        "-out", str(prefix), "-title", f"FileDB fusion isoforms {release_id}"], check=True)
        database_files = sorted(p.name for p in tmp.glob("fusion_isoforms.*") if p != fasta)
        if not database_files:
            raise SystemExit("makeblastdb completed without producing database artifacts.")
        manifest = {"schema_version": 1, "database_type": "nucl", "release_id": release_id,
                    "built_at": dt.datetime.now(dt.timezone.utc).isoformat(), "sequence_count": len(subjects),
                    "total_bases": total_bases, "makeblastdb_version": version,
                    "input_record_count": input_record_count,
                    "duplicate_sequence_count": duplicate_sequence_count,
                    "database_files": database_files,
                    "source": {"directory": str(source), "shards": {p.name: sha256(p) for p in shard_paths}},
                    "subjects": subjects}
        (tmp / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        if output.exists():
            raise SystemExit(f"Refusing to overwrite existing release directory: {output}")
        fasta.unlink()
        shutil.move(str(tmp), str(output))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=Path("docs/data/sample-reconstructed-details"))
    parser.add_argument("--catalog", type=Path, default=Path("docs/data/genome-browser/isoforms.json"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--release-id", required=True)
    parser.add_argument("--makeblastdb", default="makeblastdb")
    args = parser.parse_args()
    build(args.source.resolve(), args.output.resolve(), args.release_id, args.makeblastdb, args.catalog.resolve())
