#!/usr/bin/env python3
"""Export a reviewed, path-free JSON snapshot for the static Fusion Atlas."""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import re
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import openpyxl

from ensembl_retired_aliases import ENSEMBL_RETIRED_GENE_REPLACEMENTS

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


def load_hgnc_aliases(path):
    aliases = {}
    if not path.is_file():
        return aliases
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            current = row.get("symbol", "")
            ensembl = row.get("ensembl_gene_id", "")
            values = {current}
            for field in ("alias_symbol", "prev_symbol"):
                values.update(x.strip() for x in row.get(field, "").split("|") if x.strip())
            for value in values:
                aliases[value] = [x for x in (current, ensembl) if x]
    return aliases


def load_platform_map(workbook_path):
    mapping = {}
    if not workbook_path.is_file():
        return mapping
    workbook = openpyxl.load_workbook(workbook_path, read_only=True, data_only=True)
    sheet = workbook["platform"]
    for row in sheet.iter_rows(min_row=2, values_only=True):
        for sample_col, platform_col in ((0, 1), (6, 7)):
            if len(row) > platform_col and row[sample_col] and row[platform_col]:
                sample, platform = str(row[sample_col]).strip(), str(row[platform_col]).strip()
                if sample in mapping and mapping[sample] != platform:
                    raise RuntimeError(f"Conflicting platform assignments for {sample}")
                mapping[sample] = platform
    workbook.close()
    return mapping


def load_gtex_gene_pair_annotations(path):
    annotations = {}
    if not path.is_file():
        return annotations
    with gzip.open(path, "rt", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            annotations[row["directional_gene_pair"]] = {
                "reported": True,
                "referenceBreakpoints": int(row.get("normal_breakpoint_count") or 0),
                "all53Tissues": row.get("present_in_all_53_tissues") == "TRUE",
                "tissues": [x.strip() for x in row.get("tissue_specific_recurrent_labels", "").split("|") if x.strip()],
                "source": "Singh et al. 2020 GTEx recurrent fusion reference",
                "level": "gene_pair",
            }
    return annotations


def load_gtex_breakpoint_annotations(path):
    annotations = {}
    if not path.is_file():
        return annotations
    with gzip.open(path, "rt", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            feature_id = row.get("feature_id", "")
            if not feature_id or feature_id in annotations:
                continue
            annotations[feature_id] = {
                "reported": row.get("gtex_normal_breakpoint_match") == "TRUE",
                "toleranceBp": int(row.get("gtex_normal_breakpoint_tolerance_bp") or 10),
                "referenceBreakpoints": int(row.get("gtex_normal_reference_breakpoint_count") or 0),
                "source": "Singh et al. 2020 GTEx recurrent fusion reference",
                "level": "breakpoint",
            }
    return annotations


def load_isoform_functional_annotations(connection):
    """Return compact, presentation-safe ORF/Pfam annotations by isoform.

    These are computational predictions imported from the completed server
    workflow.  They deliberately describe observed prediction outputs only;
    no parental-domain retention/disruption call is inferred here.
    """
    available = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='entity_annotation'"
    ).fetchone()
    if not available:
        return {}
    annotations = defaultdict(lambda: {"orfs": [], "pfamDomains": [], "pfamScanned": False})
    for row in rows(connection, """
        SELECT entity_id, annotation_type, annotation_value
        FROM entity_annotation
        WHERE source_id='transdecoder_pfam_fusion_orfs_2026_11_19'
          AND entity_type='isoform'
        ORDER BY entity_id, annotation_type, source_record_id
    """):
        target = annotations[row["entity_id"]]
        kind, value = row["annotation_type"], row["annotation_value"]
        if kind == "orf_prediction":
            try:
                target["orfs"].append(json.loads(value))
            except json.JSONDecodeError:
                continue
        elif kind == "domain_pfam":
            try:
                target["pfamDomains"].append(json.loads(value))
            except json.JSONDecodeError:
                continue
        elif kind == "orf_parental_cds_frame":
            try:
                target["parentalCdsFrame"] = json.loads(value)
            except json.JSONDecodeError:
                continue
        elif kind == "domain_scan_status":
            target["pfamScanned"] = value == "PFAM_SCANNED"
    return dict(annotations)


def load_mature_rna_annotations(connection):
    """Return the V4 sequence-resource and terminal-evidence labels by isoform."""
    available = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='entity_annotation'"
    ).fetchone()
    if not available:
        return {}
    output = {}
    for row in rows(connection, """
        SELECT entity_id, annotation_type, annotation_value
        FROM entity_annotation
        WHERE source_id='v4_mature_fusion_isoform_reconstruction_2026_11_30'
          AND entity_type='isoform'
          AND annotation_type IN ('mature_rna_sequence_status','annotation_supported_full_length')
        ORDER BY entity_id, annotation_type
    """):
        try:
            value = json.loads(row["annotation_value"])
        except json.JSONDecodeError:
            continue
        target = output.setdefault(row["entity_id"], {})
        if row["annotation_type"] == "mature_rna_sequence_status":
            target["sequenceAvailable"] = bool(value.get("sequence_available"))
            target["sequenceClass"] = value.get("sequence_class")
            target["selectedSample"] = value.get("selected_sample_id")
        else:
            target["annotationSupportedFullLength"] = bool(value.get("annotation_supported_full_length"))
            target["fullLengthSupportingSamples"] = value.get("supporting_sample_count", 0)
    return output


def load_gene_models(gtf_path, wanted_genes, hgnc_aliases):
    """Select MANE, Ensembl-canonical, or longest transcript and load exons."""
    lookup = {}
    expanded = set()
    for gene in wanted_genes:
        targets = [gene]
        if gene in ENSEMBL_RETIRED_GENE_REPLACEMENTS:
            targets.append(ENSEMBL_RETIRED_GENE_REPLACEMENTS[gene])
        targets.extend(hgnc_aliases.get(gene, []))
        lookup[gene] = list(dict.fromkeys(x for x in targets if x))
        expanded.update(lookup[gene])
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
            keys = {gene_id, gene_name} & expanded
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
    models_by_key = {}
    for key, model in selected.items():
        clean_model = {k: v for k, v in model.items() if k != "rank"}
        clean_model["exons"] = [list(x) for x in sorted({tuple(x) for x in clean_model["exons"]})]
        models_by_key[key] = clean_model
    output = {}
    for gene, targets in lookup.items():
        for target in targets:
            if target in models_by_key:
                model = dict(models_by_key[target])
                model["queryGene"] = gene
                if target != gene:
                    model["annotationMatch"] = target
                output[gene] = model
                break
    return output


def shard_number(feature_id, count=64):
    return sum(ord(char) for char in feature_id) % count


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", default="analysis/database/fusion_longread_core.sqlite")
    parser.add_argument("--output", default="docs/data/fusion-atlas.json")
    parser.add_argument("--gtf", default="analysis/reference/Homo_sapiens.GRCh38.115.gtf.gz")
    parser.add_argument("--hgnc", default="analysis/reference/hgnc_complete_set.txt")
    parser.add_argument(
        "--min-gene-model-coverage",
        type=float,
        default=0.95,
        help="Minimum required canonical-model coverage across displayed gene-pair partners.",
    )
    parser.add_argument("--sample-workbook", default="outputs/sample_alignment_metrics/样本信息比对_含比对指标.xlsx")
    parser.add_argument("--gtex-gene-pairs", default="analysis_WithoutNormalSample/reference/GTEx_Singh2020/processed/gtex_normal_directional_gene_pairs.tsv.gz")
    parser.add_argument("--gtex-breakpoints", default="analysis/result/02.external_normal_annotation/02_breakpoint_sample_calls_with_gtex_normal_annotation.tsv.gz")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[3]
    database = (root / args.database).resolve()
    output = (root / args.output).resolve()
    gtf = (root / args.gtf).resolve()
    hgnc = (root / args.hgnc).resolve()
    sample_workbook = (root / args.sample_workbook).resolve()
    gtex_gene_pairs = load_gtex_gene_pair_annotations((root / args.gtex_gene_pairs).resolve())
    gtex_breakpoints = load_gtex_breakpoint_annotations((root / args.gtex_breakpoints).resolve())
    if not database.is_file():
        raise SystemExit(f"Database not found: {database}")
    if not 0 <= args.min_gene_model_coverage <= 1:
        raise SystemExit("--min-gene-model-coverage must be between 0 and 1")
    if not gtf.is_file():
        raise SystemExit(
            f"Gene-model GTF not found: {gtf}. Refusing public-site export because "
            "it would publish detail pages without canonical transcript structure. "
            "Set --gtf to a readable GTF reference."
        )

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
    counts["normalDetectedIsoforms"] = connection.execute(
        "SELECT COUNT(*) FROM isoform_normal_annotation WHERE normal_detected=1"
    ).fetchone()[0] if connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='isoform_normal_annotation'"
    ).fetchone() else 0
    counts["matureSequenceAvailableIsoforms"] = connection.execute(
        "SELECT COUNT(*) FROM isoform_sequence"
    ).fetchone()[0]
    counts["annotationSupportedFullLengthIsoforms"] = connection.execute(
        "SELECT COUNT(*) FROM entity_annotation "
        "WHERE source_id='v4_mature_fusion_isoform_reconstruction_2026_11_30' "
        "AND entity_type='isoform' "
        "AND annotation_type='annotation_supported_full_length' "
        "AND annotation_value LIKE '%\"annotation_supported_full_length\":true%'"
    ).fetchone()[0]
    has_reconstruction_evidence = bool(connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='isoform_reconstruction_evidence'"
    ).fetchone())
    if has_reconstruction_evidence:
        evidence_counts = dict(connection.execute(
            "SELECT status, COUNT(*) FROM isoform_reconstruction_evidence WHERE run_id=? GROUP BY status",
            (run_id,)).fetchall())
        counts["reconstructedSampleCalls"] = evidence_counts.get("PASS", 0)
        counts["unresolvedSampleCalls"] = evidence_counts.get("FAILED", 0)
        counts["terminalAndCdsSampleCalls"] = connection.execute(
            "SELECT COUNT(*) FROM isoform_reconstruction_evidence WHERE run_id=? "
            "AND terminal_evidence_tier='TERMINAL_AND_CDS_SPAN_SUPPORTED'", (run_id,)
        ).fetchone()[0]
    counts["pendingSamples"] = connection.execute(
        "SELECT COUNT(*) FROM sample_run_status WHERE run_id=? AND data_status='pending_no_calls'", (run_id,)
    ).fetchone()[0]

    samples = rows(connection, """
        SELECT s.sample_id AS id, s.cohort, COALESCE(s.cell_line,'') AS cellLine,
               COALESCE(s.cancer,'') AS cancer, COALESCE(s.project,'') AS project,
               COALESCE(s.platform,'') AS platform, COALESCE(st.data_status,'') AS status,
               s.total_reads AS totalReads, s.mapped_reads AS mappedReads,
               (SELECT COUNT(*) FROM gene_pair_sample_call c WHERE c.sample_id=s.sample_id AND c.run_id=?) AS genePairs,
               (SELECT COUNT(*) FROM breakpoint_sample_call c WHERE c.sample_id=s.sample_id AND c.run_id=?) AS breakpoints,
               (SELECT COUNT(*) FROM isoform_sample_call c WHERE c.sample_id=s.sample_id AND c.run_id=?) AS isoforms
        FROM sample s
        LEFT JOIN sample_run_status st ON st.sample_id=s.sample_id AND st.run_id=?
        ORDER BY isoforms DESC, genePairs DESC, s.sample_id
    """, (run_id, run_id, run_id, run_id))
    platform_map = load_platform_map(sample_workbook)
    for sample in samples:
        sample["platform"] = platform_map.get(sample["id"], sample["platform"])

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
               (SELECT COUNT(*) FROM isoform i WHERE i.gene_pair_id=g.gene_pair_id) AS isoforms,
               (SELECT COUNT(*) FROM isoform i
                JOIN isoform_normal_annotation n ON n.isoform_id=i.isoform_id
                WHERE i.gene_pair_id=g.gene_pair_id AND n.normal_detected=1) AS normalDetectedIsoforms
        FROM gene_pair g
        JOIN gene_pair_sample_call c ON c.gene_pair_id=g.gene_pair_id AND c.run_id=?
        JOIN sample s ON s.sample_id=c.sample_id
        GROUP BY g.gene_pair_id ORDER BY cancerSamples DESC, normalSamples ASC, g.gene_pair_id
    """, (run_id,))

    gene_types = defaultdict(list)
    if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='gene_function_annotation'").fetchone():
        for annotation in rows(connection, """
            SELECT gene_symbol, function_type, source_id, evidence_detail
            FROM gene_function_annotation ORDER BY gene_symbol, function_type
        """):
            gene_types[annotation.pop("gene_symbol")].append(annotation)
    for pair in pair_rows:
        pair["leftGeneTypes"] = gene_types.get(pair["leftGene"], [])
        pair["rightGeneTypes"] = gene_types.get(pair["rightGene"], [])

    observations = defaultdict(list)
    for row in rows(connection, """
        SELECT c.gene_pair_id, c.sample_id AS sampleId, s.cohort,
               COALESCE(s.cell_line,'') AS cellLine, COALESCE(s.cancer,'') AS cancer,
               COALESCE(s.platform,'') AS platform, c.sample_support_reads AS reads,
               s.mapped_reads AS mappedReads,
               c.high_confidence_reason AS reason
        FROM gene_pair_sample_call c JOIN sample s ON s.sample_id=c.sample_id
        WHERE c.run_id=? ORDER BY c.gene_pair_id, c.sample_support_reads DESC
    """, (run_id,)):
        row["platform"] = platform_map.get(row["sampleId"], row["platform"])
        row["ffpm"] = round(row["reads"] * 1_000_000 / row["mappedReads"], 6) if row.get("mappedReads") else None
        observations[row.pop("gene_pair_id")].append(row)

    isoform_observations = defaultdict(list)
    for row in rows(connection, """
        SELECT c.isoform_id, c.sample_id AS sampleId,
               COALESCE(s.cell_line,'') AS cellLine, COALESCE(s.cancer,'') AS cancer,
               COALESCE(s.platform,'') AS platform, c.sample_support_reads AS reads,
               s.mapped_reads AS mappedReads
        FROM isoform_sample_call c JOIN sample s ON s.sample_id=c.sample_id
        WHERE c.run_id=? ORDER BY c.isoform_id, c.sample_support_reads DESC
    """, (run_id,)):
        row["platform"] = platform_map.get(row["sampleId"], row["platform"])
        row["ffpm"] = round(row["reads"] * 1_000_000 / row["mappedReads"], 6) if row.get("mappedReads") else None
        isoform_observations[row.pop("isoform_id")].append(row)

    isoform_sequences = {}
    if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='isoform_sequence'").fetchone():
        for row in rows(connection, """
            SELECT s.isoform_id, s.sequence_id, s.sample_id, s.nr_isoform_id, s.sequence_type,
                   s.sequence_class, s.sequence_source, s.support_reads, o.sequence_length,
                   breakpoint_offset, breakpoint_mapping_method, rna_fusion_junction, left_transcript_id,
                   right_transcript_id, five_prime_completion, three_prime_completion,
                   transcript_pair_selection_method, association_rule,
                   rna_junction_relationship, original_partner_order, orientation_normalized,
                   sequence_equivalence_class, sequence_equivalence_group_size,
                   sequence_review_status, o.sequence
            FROM isoform_sequence s JOIN sequence_object o ON o.sequence_id=s.sequence_id
        """):
            isoform_sequences[row.pop("isoform_id")] = {
                "id": row["sequence_id"], "sampleId": row["sample_id"],
                "nrIsoformId": row["nr_isoform_id"], "type": row["sequence_type"],
                "class": row["sequence_class"], "source": row["sequence_source"],
                "supportReads": row["support_reads"],
                "length": row["sequence_length"], "breakpointOffset": row["breakpoint_offset"],
                "breakpointMapping": row["breakpoint_mapping_method"],
                "rnaFusionJunction": row["rna_fusion_junction"], "bases": row["sequence"],
                "leftTranscript": row["left_transcript_id"], "rightTranscript": row["right_transcript_id"],
                "fivePrimeCompletion": row["five_prime_completion"],
                "threePrimeCompletion": row["three_prime_completion"],
                "pairSelection": row["transcript_pair_selection_method"],
                "associationRule": row["association_rule"],
                "rnaJunctionRelationship": row["rna_junction_relationship"],
                "originalPartnerOrder": row["original_partner_order"],
                "orientationNormalized": bool(row["orientation_normalized"]),
                "equivalenceClass": row["sequence_equivalence_class"],
                "equivalenceGroupSize": row["sequence_equivalence_group_size"],
                "sequenceReviewStatus": row["sequence_review_status"],
            }

    isoform_functional_annotations = load_isoform_functional_annotations(connection)
    mature_rna_annotations = load_mature_rna_annotations(connection)
    reconstruction_by_isoform = defaultdict(list)
    if has_reconstruction_evidence:
        for evidence in rows(connection, """SELECT isoform_id, sample_id, status,
                    COALESCE(failure_reason,'') AS failureReason,
                    COALESCE(sequence_class,'') AS sequenceClass,
                    COALESCE(terminal_evidence_tier,'') AS terminalEvidenceTier,
                    COALESCE(clean_support_reads,0) AS cleanSupportReads,
                    COALESCE(modal_chain_support_reads,0) AS modalChainSupportReads
                FROM isoform_reconstruction_evidence WHERE run_id=?
                ORDER BY sample_id""", (run_id,)):
            reconstruction_by_isoform[evidence.pop("isoform_id")].append(evidence)

    isoforms = defaultdict(list)
    for row in rows(connection, """
        SELECT i.breakpoint_id, i.isoform_id AS id, i.splice_type AS spliceType,
               COALESCE(i.internal_junction_chain,'') AS junctionChain,
               COUNT(DISTINCT CASE WHEN s.cohort='Cancer' THEN c.sample_id END) AS cancerSamples,
               COUNT(DISTINCT CASE WHEN s.cohort='Normal' THEN c.sample_id END) AS normalSamples,
               SUM(c.sample_support_reads) AS supportReads,
               COALESCE(n.normal_detected,0) AS normalDetected,
               COALESCE(n.normal_match_level,'NOT_DETECTED') AS normalMatchLevel,
               COALESCE(n.normal_gene_pair_detected,0) AS normalGenePairDetected,
               COALESCE(n.normal_breakpoint_detected,0) AS normalBreakpointDetected,
               COALESCE(n.normal_chain_detected,0) AS normalChainDetected,
               COALESCE(n.normal_sample_count,0) AS normalLongReadSamples,
               COALESCE(n.normal_cell_type_count,0) AS normalCellTypes,
               COALESCE(n.normal_samples,'') AS normalSampleIds,
               COALESCE(n.normal_cell_types,'') AS normalCellTypeNames,
               COALESCE(n.normal_cancer_contexts,'') AS normalCancerContexts,
               COALESCE(n.normal_total_support_reads,0) AS normalSupportReads,
               COALESCE(n.coordinate_tolerance_bp,5) AS normalMatchToleranceBp
        FROM isoform i
        JOIN isoform_sample_call c ON c.isoform_id=i.isoform_id AND c.run_id=?
        JOIN sample s ON s.sample_id=c.sample_id
        LEFT JOIN isoform_normal_annotation n ON n.isoform_id=i.isoform_id
        GROUP BY i.isoform_id ORDER BY supportReads DESC
    """, (run_id,)):
        breakpoint_id = row.pop("breakpoint_id")
        for field in ("normalDetected", "normalGenePairDetected", "normalBreakpointDetected", "normalChainDetected"):
            row[field] = bool(row[field])
        for field in ("normalSampleIds", "normalCellTypeNames", "normalCancerContexts"):
            row[field] = [x for x in row[field].split(",") if x]
        row["expression"] = isoform_observations.get(row["id"], [])
        row["sequence"] = isoform_sequences.get(row["id"])
        if has_reconstruction_evidence:
            row["reconstructionBySample"] = reconstruction_by_isoform.get(row["id"], [])
        if row["id"] in mature_rna_annotations:
            row["matureRnaEvidence"] = mature_rna_annotations[row["id"]]
        if row["id"] in isoform_functional_annotations:
            row["functionalAnnotation"] = isoform_functional_annotations[row["id"]]
        isoforms[breakpoint_id].append(row)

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
        row["normalTissueEvidence"] = gtex_breakpoints.get(row["id"], {
            "reported": False, "toleranceBp": 10, "referenceBreakpoints": 0,
            "source": "Singh et al. 2020 GTEx recurrent fusion reference", "level": "breakpoint",
        })
        row["isoforms"] = isoforms.get(row["id"], [])
        breakpoints[gene_pair].append(row)

    wanted_genes = {pair[side] for pair in pair_rows for side in ("leftGene", "rightGene")}
    gene_models = load_gene_models(gtf, wanted_genes, load_hgnc_aliases(hgnc))
    model_slots = len(pair_rows) * 2
    models_present = sum(
        gene_models.get(pair[side]) is not None
        for pair in pair_rows
        for side in ("leftGene", "rightGene")
    )
    model_coverage = models_present / model_slots if model_slots else 1.0
    print(
        f"Gene-model coverage: {models_present:,}/{model_slots:,} "
        f"({model_coverage:.2%})"
    )
    if model_coverage < args.min_gene_model_coverage:
        raise SystemExit(
            f"Gene-model coverage {model_coverage:.2%} is below the required "
            f"{args.min_gene_model_coverage:.2%}; refusing to publish incomplete "
            "detail-page transcript structures."
        )
    cell_line_pairs = defaultdict(set)
    for gene_pair_id, items in observations.items():
        for item in items:
            if item.get("cellLine"):
                cell_line_pairs[item["cellLine"]].add(gene_pair_id)
    cell_line_burden = [{"cellLine": cell_line, "genePairs": len(features)}
                        for cell_line, features in sorted(cell_line_pairs.items(), key=lambda item: (-len(item[1]), item[0]))]
    cancer_cell_lines = defaultdict(lambda: defaultdict(set))
    for gene_pair_id, items in observations.items():
        for item in items:
            cancer = item.get("cancer", "")
            cell_line = item.get("cellLine", "")
            if cancer and cell_line:
                cancer_cell_lines[cancer][cell_line].add(gene_pair_id)
    cancer_summary = []
    for cancer in sorted({sample["cancer"] for sample in samples if sample["cancer"]}):
        cancer_samples = [sample for sample in samples if sample["cancer"] == cancer]
        lines = cancer_cell_lines.get(cancer, {})
        cancer_summary.append({
            "cancer": cancer,
            "sampleCount": len(cancer_samples),
            "cellLineCount": len({sample["cellLine"] for sample in cancer_samples if sample["cellLine"]}),
            "genePairs": len(set().union(*lines.values())) if lines else 0,
            "cellLines": [{"name": name, "genePairs": len(features)}
                          for name, features in sorted(lines.items(), key=lambda item: (-len(item[1]), item[0]))],
        })
    for pair in pair_rows:
        pair["normalTissueEvidence"] = gtex_gene_pairs.get(pair["id"], {
            "reported": False, "referenceBreakpoints": 0, "all53Tissues": False, "tissues": [],
            "source": "Singh et al. 2020 GTEx recurrent fusion reference", "level": "gene_pair",
        })
    detail_shards = defaultdict(dict)
    for pair in pair_rows:
        detail_shards[shard_number(pair["id"])][pair["id"]] = {
            "observations": observations.get(pair["id"], []),
            "breakpointDetails": breakpoints.get(pair["id"], []),
            "geneModels": {pair["leftGene"]: gene_models.get(pair["leftGene"]),
                           pair["rightGene"]: gene_models.get(pair["rightGene"])},
            "normalTissueEvidence": pair["normalTissueEvidence"],
        }

    hotspots = rows(connection, """
        SELECT gene, partner_count AS partnerCount, breakpoint_count AS breakpointCount,
               project_count AS projectCount, normalized_partner_entropy AS partnerEntropy,
               hotspot_level AS level, COALESCE(exclusion_reason,'') AS reason
        FROM hotspot_gene WHERE run_id=? AND hotspot_level IN ('strong','extreme')
        ORDER BY partner_count DESC
    """, (run_id,))
    payload = {
        "meta": {"title": "Pan-Cancer Fusion RNA Isoform Atlas", "runId": run_id,
                 "databaseSchema": run["schema_version"],
                 "exportedAt": datetime.now(timezone.utc).isoformat(),
                 "detailShards": 64,
                 "note": "Cancer-only standardized high-confidence calls; details are loaded on demand."},
        "counts": counts, "samples": samples, "cellLineBurden": cell_line_burden,
        "cancerSummary": cancer_summary,
        "genePairs": pair_rows, "hotspots": hotspots,
        "geneFunctionTypes": {
            "KINASE": "Kinase", "TRANSCRIPTION_FACTOR": "Transcription factor",
            "LNCRNA": "lncRNA", "TUMOR_SUPPRESSOR": "Tumor suppressor",
            "ONCOGENE": "Oncogene", "EPIGENETIC_MODIFIER": "Epigenetic modifier",
        },
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    if has_reconstruction_evidence:
        call_rows = rows(connection, """
            SELECT c.sample_id AS sampleId, c.isoform_id AS isoformId,
                   b.gene_pair_id AS pairId, g.left_gene AS leftGene,
                   g.right_gene AS rightGene, c.sample_support_reads AS supportReads,
                   e.status, COALESCE(e.nr_isoform_id,'') AS nrIsoformId,
                   COALESCE(e.failure_reason,'') AS failureReason,
                   COALESCE(e.sequence_class,'') AS sequenceClass,
                   COALESCE(e.terminal_evidence_tier,'') AS terminalEvidenceTier
            FROM isoform_sample_call c
            JOIN isoform i ON i.isoform_id=c.isoform_id
            JOIN breakpoint b ON b.breakpoint_id=i.breakpoint_id
            JOIN gene_pair g ON g.gene_pair_id=b.gene_pair_id
            JOIN isoform_reconstruction_evidence e
              ON e.run_id=c.run_id AND e.sample_id=c.sample_id AND e.isoform_id=c.isoform_id
            WHERE c.run_id=? ORDER BY c.sample_support_reads DESC, c.sample_id
        """, (run_id,))
        if len(call_rows) != counts["isoformCalls"]:
            raise ValueError("Explorer call index must cover every sample-level isoform call")
        for call in call_rows:
            call["isoformKey"] = hashlib.sha1(call.pop("isoformId").encode()).hexdigest()[:12]
        (output.parent / "explorer-calls.json").write_text(
            json.dumps(call_rows, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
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

    # Sequence tools use dedicated shards so opening a fusion detail never has
    # to download the complete sequence collection.  The BLAST-like browser
    # tool loads these shards only after the user starts a search.
    sequence_tool_dir = output.parent / "sequence-tools"
    sequence_tool_dir.mkdir(parents=True, exist_ok=True)
    sequence_shards = defaultdict(list)
    sequence_catalog = []
    for row in rows(connection, """
        SELECT s.isoform_id AS id, i.gene_pair_id AS pairId, i.fusion_name AS fusion,
               i.splice_type AS spliceType, s.sequence_type AS type,
               s.sequence_class AS class, o.sequence_length AS length,
               s.breakpoint_offset AS junctionOffset, s.sample_id AS sampleId,
               s.support_reads AS supportReads, s.rna_fusion_junction AS rnaFusionJunction,
               s.rna_junction_relationship AS rnaJunctionRelationship,
               s.sequence_id AS sequenceId, o.sequence AS bases
        FROM isoform_sequence s JOIN sequence_object o ON o.sequence_id=s.sequence_id
        JOIN isoform i ON i.isoform_id=s.isoform_id
        ORDER BY i.fusion_name, s.isoform_id
    """):
        shard = shard_number(row["id"])
        metadata = {key: row[key] for key in (
            "id", "pairId", "fusion", "spliceType", "type", "class", "length",
            "junctionOffset", "sampleId", "supportReads", "rnaFusionJunction",
            "rnaJunctionRelationship", "sequenceId")}
        metadata["shard"] = shard
        sequence_catalog.append(metadata)
        sequence_shards[shard].append({**metadata, "bases": row["bases"]})
    (sequence_tool_dir / "catalog.json").write_text(
        json.dumps(sequence_catalog, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    for shard in range(64):
        (sequence_tool_dir / f"{shard:02d}.json").write_text(
            json.dumps(sequence_shards.get(shard, []), ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8")
    connection.close()
    print(f"Created: {output}")
    print(f"Bytes: {output.stat().st_size:,}")


if __name__ == "__main__":
    main()
