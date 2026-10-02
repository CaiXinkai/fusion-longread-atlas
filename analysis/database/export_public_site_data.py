#!/usr/bin/env python3
"""Export a reviewed, path-free JSON snapshot for the static Fusion Atlas."""
from __future__ import annotations

import argparse
import gzip
import json
import re
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ATTRIBUTE_RE = re.compile(r'(\w+) "([^"]*)"')


def rows(connection, sql, parameters=()):
    return [dict(x) for x in connection.execute(sql, parameters)]


def parse_attributes(text):
    result = {}
    for key, value in ATTRIBUTE_RE.findall(text):
        if key == "tag":
            result.setdefault("tag", []).append(value)
        else:
            result[key] = value
    return result


def load_gene_models(gtf_path, wanted_genes):
    """Select MANE, Ensembl-canonical, or longest transcript and load exons."""
    opener = gzip.open if gtf_path.suffix == ".gz" else open
    selected = {}
    with opener(gtf_path, "rt", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if line.startswith("#"):
                continue
            fields = line.rstrip("\n").split("\t")
            if len(fields) < 9 or fields[2] != "transcript":
                continue
            attrs = parse_attributes(fields[8])
            gene_id = attrs.get("gene_id", "").split(".")[0]
            gene_name = attrs.get("gene_name", "")
            keys = {gene_id, gene_name} & wanted_genes
            if not keys:
                continue
            tags = set(attrs.get("tag", []))
            biotype = attrs.get("transcript_biotype", attrs.get("transcript_type", ""))
            start, end = int(fields[3]), int(fields[4])
            rank = (0 if "MANE_Select" in tags else 1 if "Ensembl_canonical" in tags else 2 if biotype == "protein_coding" else 3,
                    -(end - start), attrs.get("transcript_id", ""))
            record = {"gene": gene_name or gene_id, "geneId": gene_id,
                      "transcriptId": attrs.get("transcript_id", ""), "chromosome": fields[0],
                      "strand": fields[6], "start": start, "end": end,
                      "selection": "MANE Select" if "MANE_Select" in tags else "Ensembl canonical" if "Ensembl_canonical" in tags else "longest transcript",
                      "exons": [], "rank": rank}
            for key in keys:
                if key not in selected or rank < selected[key]["rank"]:
                    selected[key] = record
    transcript_to_keys = defaultdict(list)
    for key, model in selected.items():
        transcript_to_keys[model["transcriptId"]].append(key)
    with opener(gtf_path, "rt", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if line.startswith("#"):
                continue
            fields = line.rstrip("\n").split("\t")
            if len(fields) < 9 or fields[2] != "exon":
                continue
            attrs = parse_attributes(fields[8])
            transcript_id = attrs.get("transcript_id", "")
            for key in transcript_to_keys.get(transcript_id, ()):
                selected[key]["exons"].append([int(fields[3]), int(fields[4])])
    output = {}
    for key, model in selected.items():
        clean_model = {k: v for k, v in model.items() if k != "rank"}
        clean_model["exons"].sort()
        output[key] = clean_model
    return output


def shard_number(feature_id, count=64):
    return sum(ord(char) for char in feature_id) % count


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", default="analysis/database/fusion_longread_core.sqlite")
    parser.add_argument("--output", default="docs/data/fusion-atlas.json")
    parser.add_argument("--gtf", default="analysis/reference/Homo_sapiens.GRCh38.115.gtf.gz")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    database = (root / args.database).resolve()
    output = (root / args.output).resolve()
    gtf = (root / args.gtf).resolve()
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

    wanted_genes = {pair[side] for pair in pair_rows for side in ("leftGene", "rightGene")}
    gene_models = load_gene_models(gtf, wanted_genes) if gtf.is_file() else {}
    cell_line_pairs = defaultdict(set)
    for gene_pair_id, items in observations.items():
        for item in items:
            if item.get("cellLine"):
                cell_line_pairs[item["cellLine"]].add(gene_pair_id)
    cell_line_burden = [{"cellLine": cell_line, "genePairs": len(features)}
                        for cell_line, features in sorted(cell_line_pairs.items(), key=lambda item: (-len(item[1]), item[0]))]
    detail_shards = defaultdict(dict)
    for pair in pair_rows:
        detail_shards[shard_number(pair["id"])][pair["id"]] = {
            "observations": observations.get(pair["id"], []),
            "breakpointDetails": breakpoints.get(pair["id"], []),
            "geneModels": {pair["leftGene"]: gene_models.get(pair["leftGene"]),
                           pair["rightGene"]: gene_models.get(pair["rightGene"])},
        }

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
                 "detailShards": 64,
                 "note": "Cancer-only standardized high-confidence calls; details are loaded on demand."},
        "counts": counts, "samples": samples, "cellLineBurden": cell_line_burden,
        "genePairs": pair_rows, "hotspots": hotspots,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    detail_dir = output.parent / "details"
    detail_dir.mkdir(parents=True, exist_ok=True)
    expected_names = set()
    for shard in range(64):
        name = f"{shard:02d}.json"
        expected_names.add(name)
        (detail_dir / name).write_text(
            json.dumps(detail_shards.get(shard, {}), ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8")
    for stale in detail_dir.glob("*.json"):
        if stale.name not in expected_names:
            stale.unlink()
    connection.close()
    print(f"Created: {output}")
    print(f"Bytes: {output.stat().st_size:,}")


if __name__ == "__main__":
    main()
