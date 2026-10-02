#!/usr/bin/env python3
"""Export a reviewed, path-free JSON snapshot for the static Fusion Atlas."""
from __future__ import annotations

import argparse
import json
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path


def rows(connection, sql, parameters=()):
    return [dict(x) for x in connection.execute(sql, parameters)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", default="analysis/database/fusion_longread_core.sqlite")
    parser.add_argument("--output", default="docs/data/fusion-atlas.json")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    database = (root / args.database).resolve()
    output = (root / args.output).resolve()
    if not database.is_file():
        raise SystemExit(f"Database not found: {database}")

    connection = sqlite3.connect(database)
    connection.row_factory = sqlite3.Row
    run = dict(connection.execute(
        "SELECT run_id, created_at, schema_version FROM pipeline_run ORDER BY created_at DESC LIMIT 1"
    ).fetchone())
    run_id = run["run_id"]
    counts = {}
    for key, table in {
        "samples": "sample", "genePairs": "gene_pair", "breakpoints": "breakpoint",
        "isoforms": "isoform", "genePairCalls": "gene_pair_sample_call",
        "breakpointCalls": "breakpoint_sample_call", "isoformCalls": "isoform_sample_call",
    }.items():
        counts[key] = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    counts["cancerSamples"] = connection.execute("SELECT COUNT(*) FROM sample WHERE cohort='Cancer'").fetchone()[0]
    counts["normalSamples"] = connection.execute("SELECT COUNT(*) FROM sample WHERE cohort='Normal'").fetchone()[0]
    counts["pendingSamples"] = connection.execute(
        "SELECT COUNT(*) FROM sample_run_status WHERE run_id=? AND data_status='pending_no_calls'", (run_id,)
    ).fetchone()[0]

    samples = rows(connection, """
        SELECT s.sample_id AS id, s.cohort, COALESCE(s.cell_line,'') AS cellLine,
               COALESCE(s.cancer,'') AS cancer, COALESCE(s.project,'') AS project,
               COALESCE(s.platform,'') AS platform, COALESCE(st.data_status,'') AS status,
               (SELECT COUNT(*) FROM gene_pair_sample_call c WHERE c.sample_id=s.sample_id AND c.run_id=?) AS genePairs,
               (SELECT COUNT(*) FROM breakpoint_sample_call c WHERE c.sample_id=s.sample_id AND c.run_id=?) AS breakpoints,
               (SELECT COUNT(*) FROM isoform_sample_call c WHERE c.sample_id=s.sample_id AND c.run_id=?) AS isoforms
        FROM sample s
        LEFT JOIN sample_run_status st ON st.sample_id=s.sample_id AND st.run_id=?
        ORDER BY isoforms DESC, genePairs DESC, s.sample_id
    """, (run_id, run_id, run_id, run_id))

    pair_rows = rows(connection, """
        SELECT g.gene_pair_id AS id, g.fusion_name AS name, g.left_gene AS leftGene,
               g.right_gene AS rightGene, COALESCE(g.fusion_rna_special_class,'none') AS specialClass,
               COUNT(DISTINCT CASE WHEN s.cohort='Cancer' THEN c.sample_id END) AS cancerSamples,
               COUNT(DISTINCT CASE WHEN s.cohort='Normal' THEN c.sample_id END) AS normalSamples,
               COUNT(DISTINCT CASE WHEN s.cohort='Cancer' THEN s.cell_line END) AS cancerCellLines,
               COUNT(DISTINCT CASE WHEN s.cohort='Normal' THEN s.cell_line END) AS normalCellLines,
               SUM(CASE WHEN s.cohort='Cancer' THEN c.sample_support_reads ELSE 0 END) AS cancerReads,
               SUM(CASE WHEN s.cohort='Normal' THEN c.sample_support_reads ELSE 0 END) AS normalReads,
               (SELECT COUNT(*) FROM breakpoint b WHERE b.gene_pair_id=g.gene_pair_id) AS breakpoints,
               (SELECT COUNT(*) FROM isoform i WHERE i.gene_pair_id=g.gene_pair_id) AS isoforms
        FROM gene_pair g
        JOIN gene_pair_sample_call c ON c.gene_pair_id=g.gene_pair_id AND c.run_id=?
        JOIN sample s ON s.sample_id=c.sample_id
        GROUP BY g.gene_pair_id ORDER BY cancerSamples DESC, normalSamples ASC, g.gene_pair_id
    """, (run_id,))

    observations = defaultdict(list)
    for row in rows(connection, """
        SELECT c.gene_pair_id, c.sample_id AS sampleId, s.cohort,
               COALESCE(s.cell_line,'') AS cellLine, COALESCE(s.cancer,'') AS cancer,
               COALESCE(s.platform,'') AS platform, c.sample_support_reads AS reads,
               c.high_confidence_reason AS reason
        FROM gene_pair_sample_call c JOIN sample s ON s.sample_id=c.sample_id
        WHERE c.run_id=? ORDER BY c.gene_pair_id, c.sample_support_reads DESC
    """, (run_id,)):
        observations[row.pop("gene_pair_id")].append(row)

    isoforms = defaultdict(list)
    for row in rows(connection, """
        SELECT i.breakpoint_id, i.isoform_id AS id, i.splice_type AS spliceType,
               COALESCE(i.internal_junction_chain,'') AS junctionChain,
               COUNT(DISTINCT CASE WHEN s.cohort='Cancer' THEN c.sample_id END) AS cancerSamples,
               COUNT(DISTINCT CASE WHEN s.cohort='Normal' THEN c.sample_id END) AS normalSamples,
               SUM(c.sample_support_reads) AS supportReads
        FROM isoform i
        JOIN isoform_sample_call c ON c.isoform_id=i.isoform_id AND c.run_id=?
        JOIN sample s ON s.sample_id=c.sample_id
        GROUP BY i.isoform_id ORDER BY supportReads DESC
    """, (run_id,)):
        isoforms[row.pop("breakpoint_id")].append(row)

    breakpoints = defaultdict(list)
    for row in rows(connection, """
        SELECT b.gene_pair_id, b.breakpoint_id AS id,
               b.left_chromosome AS leftChr, b.left_position AS leftPos, b.left_strand AS leftStrand,
               b.right_chromosome AS rightChr, b.right_position AS rightPos, b.right_strand AS rightStrand,
               COUNT(DISTINCT CASE WHEN s.cohort='Cancer' THEN c.sample_id END) AS cancerSamples,
               COUNT(DISTINCT CASE WHEN s.cohort='Normal' THEN c.sample_id END) AS normalSamples,
               SUM(c.sample_support_reads) AS supportReads
        FROM breakpoint b
        JOIN breakpoint_sample_call c ON c.breakpoint_id=b.breakpoint_id AND c.run_id=?
        JOIN sample s ON s.sample_id=c.sample_id
        GROUP BY b.breakpoint_id ORDER BY supportReads DESC
    """, (run_id,)):
        gene_pair = row.pop("gene_pair_id")
        row["isoforms"] = isoforms.get(row["id"], [])
        breakpoints[gene_pair].append(row)

    for pair in pair_rows:
        pair["observations"] = observations.get(pair["id"], [])
        pair["breakpointDetails"] = breakpoints.get(pair["id"], [])

    hotspots = rows(connection, """
        SELECT gene, partner_count AS partnerCount, breakpoint_count AS breakpointCount,
               project_count AS projectCount, normalized_partner_entropy AS partnerEntropy,
               hotspot_level AS level, COALESCE(exclusion_reason,'') AS reason
        FROM hotspot_gene WHERE run_id=? AND hotspot_level IN ('strong','extreme')
        ORDER BY partner_count DESC
    """, (run_id,))
    payload = {
        "meta": {"title": "Fusion Long-read Atlas", "runId": run_id,
                 "databaseSchema": run["schema_version"],
                 "exportedAt": datetime.now(timezone.utc).isoformat(),
                 "note": "Public snapshot contains standardized high-confidence calls only; local paths and raw sequences are excluded."},
        "counts": counts, "samples": samples, "genePairs": pair_rows, "hotspots": hotspots,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    connection.close()
    print(f"Created: {output}")
    print(f"Bytes: {output.stat().st_size:,}")


if __name__ == "__main__":
    main()
