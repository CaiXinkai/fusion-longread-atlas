"""Export the sequence-supported sample-level calls used by Fusion explorer.

The full 25,405-call audit remains in the database and explorer-calls.json.
This index deliberately contains only PASS calls with a published isoform
sequence; it is not a new fusion-calling or ORF analysis step.
"""

import argparse
from collections import defaultdict
import json
import sqlite3
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--detail-dir", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args()

    with sqlite3.connect(args.database) as db:
        db.row_factory = sqlite3.Row
        run_id = db.execute(
            "SELECT run_id FROM pipeline_run ORDER BY created_at DESC LIMIT 1"
        ).fetchone()["run_id"]
        records = [dict(row) for row in db.execute("""
            SELECT c.sample_id AS sampleId, c.isoform_id AS isoformId,
                   b.breakpoint_id AS breakpointId,
                   b.gene_pair_id AS pairId, g.left_gene AS leftGene,
                   g.right_gene AS rightGene,
                   COALESCE(s.cell_line,'') AS cellLine,
                   COALESCE(s.cancer,'') AS cancer,
                   c.sample_support_reads AS supportReads,
                   COALESCE(e.nr_isoform_id,'') AS nrIsoformId,
                   e.sequence_class AS sequenceClass,
                   e.terminal_evidence_tier AS terminalEvidenceTier,
                   e.clean_support_reads AS cleanSupportReads,
                   e.modal_chain_support_reads AS modalChainSupportReads
            FROM isoform_sample_call c
            JOIN isoform i ON i.isoform_id=c.isoform_id
            JOIN breakpoint b ON b.breakpoint_id=i.breakpoint_id
            JOIN gene_pair g ON g.gene_pair_id=b.gene_pair_id
            JOIN sample s ON s.sample_id=c.sample_id
            JOIN isoform_reconstruction_evidence e
              ON e.run_id=c.run_id AND e.sample_id=c.sample_id
             AND e.isoform_id=c.isoform_id
            JOIN isoform_sequence q ON q.isoform_id=c.isoform_id
            WHERE c.run_id=? AND e.status='PASS'
            ORDER BY c.sample_support_reads DESC, c.sample_id, c.isoform_id
        """, (run_id,))]
        expected = db.execute("""
            SELECT COUNT(*) FROM isoform_reconstruction_evidence
            WHERE run_id=? AND status='PASS'
        """, (run_id,)).fetchone()[0]
        sequence_rows = [dict(row) for row in db.execute("""
            SELECT b.gene_pair_id AS pairId, q.isoform_id AS isoformId,
                   q.sequence_type AS type, q.sequence_class AS class,
                   q.sample_id AS sampleId, q.support_reads AS supportReads,
                   q.breakpoint_offset AS breakpointOffset,
                   q.rna_fusion_junction AS rnaFusionJunction,
                   o.sequence_length AS length, o.sequence AS bases
            FROM isoform_sequence q
            JOIN sequence_object o ON o.sequence_id=q.sequence_id
            JOIN isoform i ON i.isoform_id=q.isoform_id
            JOIN breakpoint b ON b.breakpoint_id=i.breakpoint_id
        """)]
    if len(records) != expected:
        raise ValueError(
            f"PASS calls with a published RNA sequence: {len(records)}; "
            f"all PASS calls: {expected}. Refusing to omit calls silently."
        )
    if any(not row["sequenceClass"] or not row["terminalEvidenceTier"] for row in records):
        raise ValueError("A sequence-supported call is missing its evidence labels")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(records, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    calls_by_isoform = defaultdict(list)
    for record in records:
        calls_by_isoform[record["isoformId"]].append(record)
    detail_by_pair = defaultdict(dict)
    for row in sequence_rows:
        isoform_id = row.pop("isoformId")
        pair_id = row.pop("pairId")
        if isoform_id in calls_by_isoform:
            detail_by_pair[pair_id][isoform_id] = {
                "sequence": row,
                "calls": calls_by_isoform[isoform_id],
            }
    if len({isoform_id for pair in detail_by_pair.values() for isoform_id in pair}) != len(calls_by_isoform):
        raise ValueError("Not every sequence-supported isoform has detail data")
    args.detail_dir.mkdir(parents=True, exist_ok=True)
    shards = defaultdict(dict)
    for pair_id, isoforms in detail_by_pair.items():
        shards[sum(map(ord, pair_id)) % 64][pair_id] = isoforms
    for shard in range(64):
        (args.detail_dir / f"{shard:02d}.json").write_text(
            json.dumps(shards[shard], ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
    summary = {
        "sequenceSupportedCalls": len(records),
        "genePairs": len({row["pairId"] for row in records}),
        "breakpoints": len({row["breakpointId"] for row in records}),
        "reconstructedIsoforms": len(calls_by_isoform),
        "samples": len({row["sampleId"] for row in records}),
        "cellLines": len({row["cellLine"] or row["sampleId"] for row in records}),
        "cancerTypes": len({row["cancer"] for row in records if row["cancer"]}),
    }
    args.summary.parent.mkdir(parents=True, exist_ok=True)
    args.summary.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps({
        "sequence_supported_calls": len(records),
        "gene_pairs": len({row["pairId"] for row in records}),
        "distinct_reconstructed_isoforms": len({row["isoformId"] for row in records}),
        "output": str(args.output),
    }))


if __name__ == "__main__":
    main()
