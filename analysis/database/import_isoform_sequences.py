#!/usr/bin/env python3
"""Import one preferred read-derived sequence for every HC isoform."""
from __future__ import annotations

import argparse
import csv
import gzip
import re
import sqlite3
from collections import defaultdict
from pathlib import Path

ATTR_RE = re.compile(r'(\w+) "([^"]*)"')


def rows(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as handle:
        yield from csv.DictReader(handle, delimiter="\t")


def fasta(path):
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        header, parts = None, []
        for line in handle:
            line = line.strip()
            if line.startswith(">"):
                if header is not None:
                    yield header, "".join(parts)
                header, parts = line[1:].split(None, 1)[0], []
            elif header is not None:
                parts.append(line)
        if header is not None:
            yield header, "".join(parts)


def integer(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def candidate_rank(row):
    return (
        row["read_sequence_type"] == "READ_CONSENSUS",
        integer(row["recovered_support_reads"]),
        integer(row["sample_support_reads"]),
        -abs(integer(row["read_sequence_length"]) - integer(row["sequence_length"])),
        row["sample_id"],
    )


def breakpoint_parts(breakpoint_id):
    parts = breakpoint_id.split("|")
    return (parts[-2], parts[-1]) if len(parts) >= 2 else ("", "")


def local_breakpoints(sample_dir, wanted):
    files = list(sample_dir.glob("*.ctat-LR-fusion.fusion_predictions.preliminary.tsv"))
    result = {}
    if not files:
        return result
    with files[0].open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            key = (row.get("#FusionName", ""), row.get("LeftBreakpoint", ""), row.get("RightBreakpoint", ""))
            if key in wanted:
                result[key] = (integer(row.get("LeftLocalBreakpoint")), integer(row.get("RightLocalBreakpoint")))
    return result


def nr_metadata(sample_dir, wanted):
    files = list(sample_dir.glob("*.fusion_isoforms.nr_metadata.tsv"))
    result = {}
    if not files:
        return result
    with files[0].open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            if row.get("nr_isoform_id") in wanted:
                result[row["nr_isoform_id"]] = row
    return result


def raw_read_offsets(sample_dir, wanted_by_read, locals_by_key):
    files = list(sample_dir.glob("*.fusion_isoforms.raw_blocks.gtf"))
    result = {}
    if not files:
        return result
    with files[0].open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            fields = line.rstrip("\n").split("\t")
            if len(fields) != 9 or fields[2] != "exon":
                continue
            attrs = dict(ATTR_RE.findall(fields[8]))
            raw_id = attrs.get("transcript_id", "")
            row = wanted_by_read.get(raw_id)
            if row is None:
                continue
            left_bp, right_bp = breakpoint_parts(row["breakpoint_id"])
            local = locals_by_key.get((row["fusion_name"], left_bp, right_bp))
            if not local:
                continue
            start, end = integer(fields[3]), integer(fields[4])
            if end == local[0]:
                result[raw_id] = integer(attrs.get("target_end"))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default="analysis/database/fusion_longread_core.sqlite")
    parser.add_argument("--catalog", default="analysis_WithoutNormalSample/result/05.isoform_sequences/05_hc_read_derived_sequence_catalog.tsv.gz")
    parser.add_argument("--fasta", default="analysis_WithoutNormalSample/result/05.isoform_sequences/05_hc_read_derived_sequences.fa.gz")
    parser.add_argument("--metadata-root", default="data/metadata")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    database, catalog, fasta_path, metadata_root = [(root / value).resolve() for value in (args.database, args.catalog, args.fasta, args.metadata_root)]
    csv.field_size_limit(100_000_000)

    best = {}
    for row in rows(catalog):
        if row["read_sequence_status"] != "PASS" or not row["read_sequence_id"]:
            continue
        current = best.get(row["feature_id"])
        if current is None or candidate_rank(row) > candidate_rank(current):
            best[row["feature_id"]] = row
    wanted_ids = {row["read_sequence_id"] for row in best.values()}
    sequences = {sequence_id: sequence for sequence_id, sequence in fasta(fasta_path) if sequence_id in wanted_ids}
    if len(sequences) != len(wanted_ids):
        raise RuntimeError(f"Missing selected FASTA records: {len(wanted_ids) - len(sequences)}")

    by_sample = defaultdict(list)
    for row in best.values():
        by_sample[row["sample_id"]].append(row)
    offsets = {}
    for sample, sample_rows in by_sample.items():
        core = metadata_root / sample / "core"
        metadata = nr_metadata(core, {row["nr_isoform_id"] for row in sample_rows})
        keys = set()
        wanted_by_read = {}
        for row in sample_rows:
            meta = metadata.get(row["nr_isoform_id"], {})
            left_bp = meta.get("left_breakpoint", "")
            right_bp = meta.get("right_breakpoint", "")
            raw_id = meta.get("representative_raw_id", "")
            row["_representative_raw_id"] = raw_id
            row["_representative_raw_length"] = integer(meta.get("representative_sequence_length"))
            keys.add((row["fusion_name"], left_bp, right_bp))
            if raw_id:
                wanted_by_read[raw_id] = row
        local = local_breakpoints(core, keys)
        offsets.update(raw_read_offsets(core, wanted_by_read, local))

    connection = sqlite3.connect(database)
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("""CREATE TABLE IF NOT EXISTS isoform_sequence (
        isoform_id TEXT PRIMARY KEY REFERENCES isoform(isoform_id) ON DELETE CASCADE,
        sequence_id TEXT NOT NULL UNIQUE, sample_id TEXT NOT NULL REFERENCES sample(sample_id),
        nr_isoform_id TEXT NOT NULL, sequence_type TEXT NOT NULL,
        consensus_method TEXT NOT NULL, support_reads INTEGER NOT NULL,
        sequence_length INTEGER NOT NULL, breakpoint_offset INTEGER,
        breakpoint_mapping_method TEXT NOT NULL, sequence TEXT NOT NULL)""")
    connection.execute("DELETE FROM isoform_sequence")
    inserted, located = 0, 0
    for feature_id, row in best.items():
        sequence = sequences[row["read_sequence_id"]]
        raw_offset = offsets.get(row.get("_representative_raw_id", ""))
        raw_length = integer(row.get("_representative_raw_length"))
        if raw_offset and raw_length and row["read_sequence_type"] == "SINGLE_READ":
            # A singleton is the original read, so the raw-read target coordinate
            # is an exact sequence coordinate.  A SPOA consensus can contain
            # insertions/deletions relative to its representative read; scaling
            # the coordinate by the two sequence lengths is therefore not a
            # valid breakpoint projection.
            boundary = max(1, min(len(sequence) - 1, raw_offset))
            method = "EXACT_SINGLE_READ"
            located += 1
        else:
            boundary = None
            method = (
                "REQUIRES_READ_TO_CONSENSUS_ALIGNMENT"
                if raw_offset and row["read_sequence_type"] == "READ_CONSENSUS"
                else "UNRESOLVED"
            )
        connection.execute("INSERT INTO isoform_sequence VALUES (?,?,?,?,?,?,?,?,?,?,?)", (
            feature_id, row["read_sequence_id"], row["sample_id"], row["nr_isoform_id"],
            row["read_sequence_type"], row["read_consensus_method"], integer(row["recovered_support_reads"]),
            len(sequence), boundary, method, sequence,
        ))
        inserted += 1
    connection.commit()
    connection.close()
    print(f"Imported isoform sequences: {inserted:,}")
    print(f"Breakpoint offsets located: {located:,}")
    print(f"Breakpoint offsets unresolved: {inserted - located:,}")


if __name__ == "__main__":
    main()
