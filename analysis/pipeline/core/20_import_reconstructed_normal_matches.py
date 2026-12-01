#!/usr/bin/env python3
"""Import structure-level normal matches for all cancer RNA reconstructions.

This table is separate from legacy HC-feature normal annotations: a feature ID
is not sufficient to identify the read-supported reconstructed splice shape.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path


def chain_key(blocks: list[dict]) -> str:
    parts = []
    for i, block in enumerate(blocks):
        first, last, plus = i == 0, i == len(blocks) - 1, block["strand"] == "+"
        start = "terminal" if (first and plus) or (last and not plus) else block["start"]
        end = "terminal" if (first and not plus) or (last and plus) else block["end"]
        parts.append(f"{start}-{end}:{block['strand']}")
    return "|".join(parts)


def structure_key(row: dict) -> str:
    return (f"{row['projectedLeftBreakpoint']}|{row['projectedRightBreakpoint']}|"
            f"{chain_key(row['leftBlocks'])}//{chain_key(row['rightBlocks'])}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--cancer-details", type=Path, required=True)
    parser.add_argument("--normal-matches", type=Path, required=True)
    parser.add_argument("--expected-cancer-records", type=int, default=16158)
    args = parser.parse_args()

    matches = json.loads(args.normal_matches.read_text(encoding="utf-8"))
    rows = []
    seen = set()
    for path in sorted(args.cancer_details.glob("*.json")):
        for pair, records in json.loads(path.read_text(encoding="utf-8")).items():
            for record in records:
                key = structure_key(record)
                match = matches.get(pair, {}).get(key)
                identity = (record["sampleId"], record["isoformId"], key)
                if identity in seen:
                    raise ValueError(f"Duplicate cancer reconstruction: {identity}")
                seen.add(identity)
                rows.append((record["sampleId"], record["isoformId"], pair, key,
                             int(match is not None), len(match["normalSamples"]) if match else 0,
                             int(match["normalCalls"]) if match else 0,
                             int(match["normalModalChainReads"]) if match else 0,
                             json.dumps(match["normalSamples"], ensure_ascii=False) if match else "[]"))
    if len(rows) != args.expected_cancer_records:
        raise ValueError(f"Expected {args.expected_cancer_records} cancer records, found {len(rows)}")

    connection = sqlite3.connect(args.database)
    try:
        with connection:
            connection.execute("""CREATE TABLE IF NOT EXISTS reconstructed_rna_normal_match (
                cancer_sample_id TEXT NOT NULL,
                cancer_feature_id TEXT NOT NULL,
                gene_pair_id TEXT NOT NULL,
                reconstructed_structure_key TEXT NOT NULL,
                normal_detected INTEGER NOT NULL CHECK (normal_detected IN (0,1)),
                normal_sample_count INTEGER NOT NULL,
                normal_call_count INTEGER NOT NULL,
                normal_modal_chain_reads INTEGER NOT NULL,
                normal_sample_ids_json TEXT NOT NULL,
                PRIMARY KEY (cancer_sample_id, cancer_feature_id, reconstructed_structure_key)
            )""")
            connection.execute("DELETE FROM reconstructed_rna_normal_match")
            connection.executemany("""INSERT INTO reconstructed_rna_normal_match VALUES
                (?,?,?,?,?,?,?,?,?)""", rows)
            connection.execute("CREATE INDEX IF NOT EXISTS idx_reconstructed_normal_pair ON reconstructed_rna_normal_match (gene_pair_id, normal_detected)")
        counts = connection.execute("SELECT COUNT(*), SUM(normal_detected), COUNT(DISTINCT CASE WHEN normal_detected=1 THEN gene_pair_id END) FROM reconstructed_rna_normal_match").fetchone()
        print(json.dumps({"cancer_sequence_records": counts[0], "normal_matched_cancer_records": counts[1],
                          "normal_matched_gene_pairs": counts[2]}, ensure_ascii=False))
    finally:
        connection.close()


if __name__ == "__main__":
    main()
