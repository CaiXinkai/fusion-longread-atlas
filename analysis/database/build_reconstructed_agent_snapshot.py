"""Stage a reconstructed-isoform SQLite snapshot without touching the live database."""
import argparse
import hashlib
import json
import sqlite3
from pathlib import Path


def build(source, output, catalog, details):
    clusters = json.loads(catalog.read_text(encoding="utf-8"))
    keep = {item["id"]: item for item in clusters}
    if len(keep) != len(clusters) or not keep:
        raise ValueError("Invalid reconstructed catalog IDs")
    representatives = {}
    for shard in sorted(details.glob("[0-9][0-9].json")):
        for records in json.loads(shard.read_text(encoding="utf-8")).values():
            for row in records:
                item = keep.get(row["isoformId"])
                if item and (item["sampleId"], item["sequenceId"]) == (
                    row["sampleId"], "SHA256:" + row["sequenceSha256"]
                ):
                    representatives[item["id"]] = row
    if representatives.keys() != keep.keys():
        raise ValueError("Missing representative sequences")

    with output.open("xb"):
        pass
    with sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True) as original, sqlite3.connect(output) as db:
        original.backup(db)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("CREATE TEMP TABLE release_isoform (id TEXT PRIMARY KEY)")
        db.executemany("INSERT INTO release_isoform VALUES (?)", [(key,) for key in keep])
        missing = db.execute("SELECT id FROM release_isoform EXCEPT SELECT isoform_id FROM isoform").fetchone()
        if missing:
            raise ValueError("Canonical isoform IDs are missing from the source database")
        allowed_calls = {(key, sample["sampleId"]) for key, item in keep.items() for sample in item["samples"]}
        db.execute("CREATE TEMP TABLE release_call (id TEXT, sample TEXT, PRIMARY KEY(id,sample))")
        db.executemany("INSERT INTO release_call VALUES (?,?)", sorted(allowed_calls))
        db.execute("""DELETE FROM isoform_reconstruction_evidence WHERE NOT EXISTS (
            SELECT 1 FROM release_call r WHERE r.id=isoform_id AND r.sample=sample_id)""")
        db.execute("""DELETE FROM isoform_sample_call WHERE NOT EXISTS (
            SELECT 1 FROM release_call r WHERE r.id=isoform_id AND r.sample=sample_id)""")
        absent = db.execute("SELECT id,sample FROM release_call EXCEPT SELECT isoform_id,sample_id FROM isoform_sample_call").fetchone()
        if absent:
            raise ValueError("Canonical sample membership is missing from the source database")
        db.execute("DELETE FROM isoform WHERE isoform_id NOT IN (SELECT id FROM release_isoform)")
        for key, row in representatives.items():
            bases = row["sequence"]
            digest = hashlib.sha256(bases.encode("ascii")).hexdigest()
            if digest != row["sequenceSha256"]:
                raise ValueError("Representative sequence checksum mismatch")
            db.execute("INSERT OR IGNORE INTO sequence_object VALUES (?,?,?,?)",
                       ("SHA256:" + digest, digest, len(bases), bases))
            update = db.execute("""UPDATE isoform_sequence SET sequence_id=(
                SELECT sequence_id FROM sequence_object WHERE sequence_sha256=?),
                sample_id=?, nr_isoform_id=?, sequence_type='REFERENCE_GUIDED_FULL_LENGTH',
                sequence_class=?, sequence_source='reconstructed_sample_catalog',
                support_reads=?, breakpoint_offset=?, breakpoint_mapping_method=?,
                rna_fusion_junction=? WHERE isoform_id=?""", (
                    digest, row["sampleId"], row["nrIsoformId"], row["sequenceClass"],
                    row["modalChainSupportReads"], row["junctionOffset"], row["projectionMethod"],
                    keep[key]["rnaFusionJunction"], key))
            if update.rowcount != 1:
                raise ValueError("Missing canonical isoform sequence association")
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("SQLite foreign-key check failed")
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite integrity check failed")
        for name, in db.execute("SELECT name FROM sqlite_schema WHERE type='view'"):
            db.execute('SELECT * FROM "' + name.replace('"', '""') + '" LIMIT 0')
        print(f"Validated draft: {len(keep)} isoforms, {len(allowed_calls)} sample memberships")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "output", "catalog", "details"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    build(args.source, args.output, args.catalog, args.details)
