#!/usr/bin/env python3
"""Export/import the current, pre-rescue sample-level isoform evidence.

Export runs beside the reconstruction outputs on the server. Import runs on
the local atlas database. Neither operation promotes rescue candidates.
"""
import argparse
import csv
import gzip
import json
import sqlite3
from collections import Counter
from pathlib import Path


FIELDS = ("sample_id", "feature_id", "nr_isoform_id", "status", "reason",
          "sequence_class", "terminal_evidence_tier", "clean_support_reads",
          "modal_chain_support_reads")
TIERS = {"TERMINAL_AND_CDS_SPAN_SUPPORTED", "ANNOTATED_BI_TERMINAL_SUPPORTED",
         "CDS_COMPLETE_SPAN_ONLY", "OBSERVED_SPAN_ONLY"}
FAILURES = {"NO_CLEAN_SINGLE_JUNCTION_READ", "NO_DOMINANT_GENOMIC_EXON_CHAIN",
            "NO_UNIQUE_NR_MATCH"}


def reader(path):
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", newline="") as handle:
        yield from csv.DictReader(handle, delimiter="\t")


def export(args):
    audit = Path(args.run_dir) / "06_reference_projected_isoform_audit.tsv.gz"
    terminal = Path(args.terminal_evidence)
    tiers = {(r["sample_id"], r["feature_id"]): r["terminal_evidence_tier"]
             for r in reader(terminal)}
    rows = []
    counts = Counter()
    for row in reader(audit):
        key = (row["sample_id"], row["feature_id"])
        status = row["status"]
        tier = tiers.get(key, "")
        reason = row.get("reason", "") if status == "FAILED" else ""
        if status == "PASS" and tier not in TIERS:
            raise ValueError(f"Missing terminal audit for passed call: {key}")
        if status == "FAILED" and (reason not in FAILURES or tier):
            raise ValueError(f"Invalid failed call: {key}, {reason}, {tier}")
        record = {field: row.get(field, "") for field in FIELDS}
        record["reason"] = reason
        record["terminal_evidence_tier"] = tier
        rows.append(record)
        counts[status] += 1
        counts[reason or tier] += 1
        if status == "PASS":
            counts[row["sequence_class"]] += 1
    if len({(r["sample_id"], r["feature_id"]) for r in rows}) != len(rows):
        raise ValueError("Duplicate sample/feature calls")
    if len(tiers) != counts["PASS"]:
        raise ValueError("Terminal audit and passed-call totals differ")
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(output, "wt", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)
    summary = {"sample_level_calls": len(rows), "sequence_available": counts["PASS"],
               "sequence_unavailable": counts["FAILED"], "breakdown": dict(counts),
               "rescue_included": False}
    print(json.dumps(summary, ensure_ascii=False))


def import_rows(args):
    records = list(reader(Path(args.input)))
    if not records or len({(r["sample_id"], r["feature_id"]) for r in records}) != len(records):
        raise ValueError("Empty or duplicated evidence bundle")
    connection = sqlite3.connect(args.database)
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        run_id = connection.execute("SELECT run_id FROM pipeline_run ORDER BY created_at DESC LIMIT 1").fetchone()[0]
        known = {(s, i) for s, i in connection.execute(
            "SELECT sample_id, isoform_id FROM isoform_sample_call WHERE run_id=?", (run_id,))}
        supplied = {(r["sample_id"], r["feature_id"]) for r in records}
        if supplied != known:
            raise ValueError(f"Call mismatch: missing={len(known-supplied)}, unknown={len(supplied-known)}")
        for row in records:
            if row["status"] == "PASS" and row["terminal_evidence_tier"] not in TIERS:
                raise ValueError("PASS without valid terminal tier")
            if row["status"] == "FAILED" and row["reason"] not in FAILURES:
                raise ValueError("FAILED without valid reason")
        with connection:
            connection.execute("""CREATE TABLE IF NOT EXISTS isoform_reconstruction_evidence (
                run_id TEXT NOT NULL, sample_id TEXT NOT NULL, isoform_id TEXT NOT NULL,
                nr_isoform_id TEXT, status TEXT NOT NULL, failure_reason TEXT,
                sequence_class TEXT, terminal_evidence_tier TEXT,
                clean_support_reads INTEGER, modal_chain_support_reads INTEGER,
                PRIMARY KEY(run_id,sample_id,isoform_id),
                FOREIGN KEY(run_id,sample_id,isoform_id)
                  REFERENCES isoform_sample_call(run_id,sample_id,isoform_id))""")
            connection.execute("DELETE FROM isoform_reconstruction_evidence WHERE run_id=?", (run_id,))
            connection.executemany("INSERT INTO isoform_reconstruction_evidence VALUES (?,?,?,?,?,?,?,?,?,?)", [
                (run_id, r["sample_id"], r["feature_id"], r["nr_isoform_id"],
                 r["status"], r["reason"], r["sequence_class"], r["terminal_evidence_tier"],
                 int(r["clean_support_reads"] or 0), int(r["modal_chain_support_reads"] or 0))
                for r in records])
        print(json.dumps({"imported_sample_level_calls": len(records), "run_id": run_id}))
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    out = sub.add_parser("export")
    out.add_argument("--run-dir", required=True)
    out.add_argument("--terminal-evidence", required=True)
    out.add_argument("--output", required=True)
    imp = sub.add_parser("import")
    imp.add_argument("--database", required=True)
    imp.add_argument("--input", required=True)
    args = parser.parse_args()
    (export if args.command == "export" else import_rows)(args)


if __name__ == "__main__":
    main()
