#!/usr/bin/env python3
"""Prepare auditable fusion-isoform inputs for ORF and protein annotation.

The nucleotide sequences imported by step 10 are reference-projected exon-chain
sequences, not raw sequencing reads.  This step therefore performs structural
QC only.  It validates each sequence against the step-07 projection audit,
materialises transcript-coordinate exon blocks, attaches the existing external
normal-background tag, and emits a QC-pass FASTA for downstream ORF analysis.

Biological properties such as read-through status, out-of-frame translation,
NMD, lack of a protein domain, or occurrence in only one sample are never used
as hard filters here.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path


BLOCK_RE = re.compile(
    r"^(left|right):chr([^:]+):(\d+)-(\d+):([+-])$", re.IGNORECASE
)
VALID_DNA = re.compile(r"^[ACGTN]+$")


def clean(value) -> str:
    return "" if value is None else str(value).strip()


def integer(value, default=None):
    try:
        return int(float(clean(value).replace(",", "")))
    except (TypeError, ValueError):
        return default


def open_text(path: Path, mode: str = "rt"):
    if str(path).endswith(".gz"):
        return gzip.open(path, mode, encoding="utf-8", newline="")
    return path.open(mode.replace("t", ""), encoding="utf-8", newline="")


def read_table(path: Path, key: str) -> dict[str, dict]:
    result = {}
    with open_text(path) as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            value = clean(row.get(key))
            if not value:
                continue
            if value in result:
                raise ValueError(f"Duplicate {key}={value!r} in {path}")
            result[value] = row
    return result


def parse_blocks(value: str) -> tuple[list[dict], list[str]]:
    blocks, errors = [], []
    for block_index, token in enumerate(filter(None, map(str.strip, clean(value).split(";"))), 1):
        match = BLOCK_RE.fullmatch(token)
        if not match:
            errors.append(f"INVALID_PROJECTED_BLOCK:{token}")
            continue
        side, chrom, start, end, strand = match.groups()
        start, end = int(start), int(end)
        if start < 1 or end < start:
            errors.append(f"INVALID_BLOCK_COORDINATES:{token}")
            continue
        blocks.append({
            "block_index": block_index,
            "parental_side": side.lower(),
            "chromosome": chrom,
            "genomic_start": start,
            "genomic_end": end,
            "genomic_strand": strand,
            "block_length": end - start + 1,
        })
    return blocks, errors


def attach_transcript_coordinates(blocks: list[dict]) -> None:
    cursor = 1
    for block in blocks:
        block["transcript_start"] = cursor
        block["transcript_end"] = cursor + block["block_length"] - 1
        cursor = block["transcript_end"] + 1


def normal_tag_priority(evidence: str) -> int:
    return {
        "GTEx_normal_breakpoint_match": 3,
        "GTEx_normal_gene_pair_match_only": 2,
        "not_reported_in_GTEx_recurrent_reference": 1,
    }.get(evidence, 0)


def normal_tag_name(evidence: str) -> str:
    return {
        "GTEx_normal_breakpoint_match": "NORMAL_BP_MATCH",
        "GTEx_normal_gene_pair_match_only": "NORMAL_GENE_PAIR_ONLY",
        "not_reported_in_GTEx_recurrent_reference": "NOT_REPORTED_IN_NORMAL_REFERENCE",
    }.get(evidence, "NORMAL_EVIDENCE_UNAVAILABLE")


def load_normal_tags(path: Path | None) -> dict[str, dict]:
    """Collapse sample-call annotations to one strongest tag per isoform."""
    if path is None or not path.is_file():
        return {}
    selected: dict[str, dict] = {}
    with open_text(path) as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            feature_id = clean(row.get("feature_id") or row.get("isoform_id"))
            if not feature_id:
                continue
            evidence = clean(row.get("external_normal_evidence"))
            previous = selected.get(feature_id)
            if previous is None or normal_tag_priority(evidence) > normal_tag_priority(
                previous.get("external_normal_evidence", "")
            ):
                selected[feature_id] = row
    return selected


def database_rows(connection: sqlite3.Connection):
    query = """
        SELECT i.isoform_id, i.breakpoint_id, i.gene_pair_id, i.fusion_name,
               i.left_gene, i.right_gene, i.splice_type, i.internal_junction_chain,
               i.left_partner_class, i.right_partner_class, i.fusion_rna_special_class,
               b.left_chromosome, b.left_position, b.left_strand,
               b.right_chromosome, b.right_position, b.right_strand,
               s.sequence_id, s.sequence_sha256, s.sequence_length, s.sequence,
               x.sequence_type, x.sequence_class, x.sequence_source, x.support_reads,
               x.breakpoint_offset, x.breakpoint_mapping_method, x.rna_fusion_junction,
               x.rna_junction_relationship, x.original_partner_order,
               x.orientation_normalized, x.sequence_equivalence_class,
               x.sequence_equivalence_group_size, x.sequence_review_status
        FROM isoform i
        JOIN breakpoint b ON b.breakpoint_id = i.breakpoint_id
        LEFT JOIN isoform_sequence x ON x.isoform_id = i.isoform_id
        LEFT JOIN sequence_object s ON s.sequence_id = x.sequence_id
        ORDER BY i.isoform_id
    """
    connection.row_factory = sqlite3.Row
    yield from connection.execute(query)


def write_tsv(path: Path, rows: list[dict], preferred_fields: list[str] | None = None) -> None:
    fields = []
    seen = set()
    for field in preferred_fields or []:
        if field not in seen:
            fields.append(field); seen.add(field)
    for row in rows:
        for field in row:
            if field not in seen:
                fields.append(field); seen.add(field)
    with open_text(path, "wt") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t",
                                lineterminator="\n", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def write_fasta(path: Path, records: list[tuple[str, str]]) -> None:
    with open_text(path, "wt") as handle:
        for header, sequence in records:
            handle.write(f">{header}\n")
            for start in range(0, len(sequence), 80):
                handle.write(sequence[start:start + 80] + "\n")


def main() -> None:
    project_root = Path(__file__).resolve().parents[3]
    default_sequence_dir = (
        project_root / "analysis_WithoutNormalSample/result/global_fusion_isoform_sequences_v4"
    )
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path,
                        default=project_root / "analysis/database/fusion_longread_core.sqlite")
    parser.add_argument("--sequence-audit", type=Path,
                        default=default_sequence_dir / "global_hc_isoform_reference_sequences.audit.tsv.gz")
    parser.add_argument("--normal-annotation", type=Path,
                        default=project_root / "analysis_WithoutNormalSample/result/02.external_normal_annotation/02_isoform_sample_calls_with_gtex_normal_annotation.tsv.gz")
    parser.add_argument("--output-dir", type=Path,
                        default=project_root / "analysis_WithoutNormalSample/result/functional_annotation/12.inputs_qc")
    parser.add_argument("--min-sequence-nt", type=int, default=60,
                        help="Hard-filter sequences shorter than this length.")
    parser.add_argument("--min-arm-nt", type=int, default=30,
                        help="Hard-filter sequences with either fusion arm shorter than this length.")
    parser.add_argument("--max-n-fraction", type=float, default=0.0,
                        help="Maximum allowed N fraction in reference-projected sequences.")
    args = parser.parse_args()

    if not args.database.is_file():
        raise FileNotFoundError(args.database)
    if not args.sequence_audit.is_file():
        raise FileNotFoundError(args.sequence_audit)
    for name, value in (("min-sequence-nt", args.min_sequence_nt),
                        ("min-arm-nt", args.min_arm_nt)):
        if value < 1:
            raise ValueError(f"--{name} must be positive")
    if not 0 <= args.max_n_fraction <= 1:
        raise ValueError("--max-n-fraction must be between 0 and 1")

    audit = read_table(args.sequence_audit, "feature_id")
    normal = load_normal_tags(args.normal_annotation)
    args.output_dir.mkdir(parents=True, exist_ok=True)

    manifest, block_rows, failures, fasta_records = [], [], [], []
    reason_counts, tag_counts = Counter(), Counter()
    structural_pass = 0

    connection = sqlite3.connect(args.database)
    try:
        for db_row in database_rows(connection):
            row = dict(db_row)
            isoform_id = row["isoform_id"]
            sequence = clean(row.get("sequence")).upper().replace("U", "T")
            record_audit = audit.get(isoform_id, {})
            record_normal = normal.get(isoform_id, {})
            errors: list[str] = []

            if not sequence:
                errors.append("MISSING_SEQUENCE")
            elif not VALID_DNA.fullmatch(sequence):
                errors.append("INVALID_SEQUENCE_ALPHABET")
            if sequence and len(sequence) < args.min_sequence_nt:
                errors.append("SEQUENCE_TOO_SHORT")
            if sequence and sequence.count("N") / len(sequence) > args.max_n_fraction:
                errors.append("EXCESSIVE_N_FRACTION")
            if clean(record_audit.get("status")) != "PASS":
                errors.append("STEP07_AUDIT_NOT_PASS")

            audit_length = integer(record_audit.get("sequence_length"))
            database_length = integer(row.get("sequence_length"))
            if sequence and database_length != len(sequence):
                errors.append("DATABASE_SEQUENCE_LENGTH_MISMATCH")
            if sequence and audit_length != len(sequence):
                errors.append("AUDIT_SEQUENCE_LENGTH_MISMATCH")

            offset = integer(row.get("breakpoint_offset"))
            audit_offset = integer(record_audit.get("junction_offset"))
            if offset is None or not sequence or not 0 < offset < len(sequence):
                errors.append("INVALID_JUNCTION_OFFSET")
            if offset != audit_offset:
                errors.append("DATABASE_AUDIT_OFFSET_MISMATCH")

            blocks, block_errors = parse_blocks(record_audit.get("projected_block_chain", ""))
            errors.extend(block_errors)
            attach_transcript_coordinates(blocks)
            if len(blocks) < 2:
                errors.append("INSUFFICIENT_PROJECTED_BLOCKS")
            sides = [block["parental_side"] for block in blocks]
            transitions = sum(a != b for a, b in zip(sides, sides[1:]))
            if sides and (sides[0] != "left" or sides[-1] != "right" or transitions != 1):
                errors.append("INVALID_PARTNER_TRANSITION")
            projected_length = sum(block["block_length"] for block in blocks)
            if sequence and projected_length != len(sequence):
                errors.append("BLOCK_LENGTH_SUM_MISMATCH")
            left_length = sum(block["block_length"] for block in blocks
                              if block["parental_side"] == "left")
            right_length = sum(block["block_length"] for block in blocks
                               if block["parental_side"] == "right")
            if offset is not None and left_length != offset:
                errors.append("LEFT_BLOCK_LENGTH_OFFSET_MISMATCH")
            if left_length < args.min_arm_nt:
                errors.append("FIVE_PRIME_ARM_TOO_SHORT")
            if right_length < args.min_arm_nt:
                errors.append("THREE_PRIME_ARM_TOO_SHORT")

            normal_evidence = clean(record_normal.get("external_normal_evidence"))
            normal_tag = normal_tag_name(normal_evidence)
            tag_counts[normal_tag] += 1
            terminal_status = clean(record_audit.get("terminal_exon_status"))
            terminal_parts = terminal_status.split("|", 1) if terminal_status else []
            five_prime_completion = terminal_parts[0] if terminal_parts else "UNKNOWN"
            three_prime_completion = terminal_parts[1] if len(terminal_parts) == 2 else "UNKNOWN"

            qc_status = "STRUCTURAL_PASS" if not errors else "STRUCTURAL_FAIL"
            output = {
                "isoform_id": isoform_id,
                "gene_pair_id": row.get("gene_pair_id", ""),
                "breakpoint_id": row.get("breakpoint_id", ""),
                "fusion_name": row.get("fusion_name", ""),
                "left_gene": row.get("left_gene", ""),
                "right_gene": row.get("right_gene", ""),
                "splice_type": row.get("splice_type", ""),
                "sequence_id": row.get("sequence_id", ""),
                "sequence_length": len(sequence),
                "junction_offset_0based_boundary": offset if offset is not None else "",
                "five_prime_arm_nt": left_length,
                "three_prime_arm_nt": right_length,
                "projected_block_count": len(blocks),
                "sequence_semantics": "REFERENCE_GUIDED_EXON_CHAIN",
                "sequence_source": row.get("sequence_source", ""),
                "support_reads": row.get("support_reads", ""),
                "rna_fusion_junction": row.get("rna_fusion_junction", ""),
                "rna_junction_relationship": row.get("rna_junction_relationship", ""),
                "orientation_normalized": row.get("orientation_normalized", ""),
                "five_prime_completion": five_prime_completion,
                "three_prime_completion": three_prime_completion,
                "terminal_transcript_ids": record_audit.get("terminal_transcript_ids", ""),
                "terminal_match_modes": record_audit.get("terminal_match_modes", ""),
                "normal_tag": normal_tag,
                "normal_source": "GTEx_Singh2020_recurrent_chimera_catalogue" if normal_evidence else "",
                "normal_external_evidence": normal_evidence,
                "normal_gene_pair_match": record_normal.get("gtex_normal_directional_gene_pair_match", ""),
                "normal_breakpoint_match": record_normal.get("gtex_normal_breakpoint_match", ""),
                "structural_qc": qc_status,
                "structural_qc_reasons": ";".join(dict.fromkeys(errors)),
            }
            manifest.append(output)

            if errors:
                for reason in dict.fromkeys(errors):
                    reason_counts[reason] += 1
                failures.append({
                    "isoform_id": isoform_id,
                    "fusion_name": row.get("fusion_name", ""),
                    "structural_qc_reasons": output["structural_qc_reasons"],
                    "sequence_length": len(sequence),
                    "junction_offset": offset if offset is not None else "",
                    "five_prime_arm_nt": left_length,
                    "three_prime_arm_nt": right_length,
                })
                continue

            structural_pass += 1
            fasta_header = (
                f"{isoform_id}|junction_offset={offset}|left_gene={row.get('left_gene', '')}"
                f"|right_gene={row.get('right_gene', '')}|sequence_semantics=REFERENCE_GUIDED_EXON_CHAIN"
            )
            fasta_records.append((fasta_header, sequence))
            for block in blocks:
                block_rows.append({
                    "isoform_id": isoform_id,
                    **block,
                    "is_fusion_facing": int(
                        (block["parental_side"] == "left" and block["transcript_end"] == offset)
                        or (block["parental_side"] == "right" and block["transcript_start"] == offset + 1)
                    ),
                })
    finally:
        connection.close()

    preferred_manifest = [
        "isoform_id", "gene_pair_id", "breakpoint_id", "fusion_name",
        "left_gene", "right_gene", "splice_type", "sequence_id", "sequence_length",
        "junction_offset_0based_boundary", "five_prime_arm_nt", "three_prime_arm_nt",
        "projected_block_count", "sequence_semantics", "support_reads",
        "five_prime_completion", "three_prime_completion", "normal_tag",
        "structural_qc", "structural_qc_reasons",
    ]
    write_tsv(args.output_dir / "12_fusion_isoform_functional_manifest.tsv.gz",
              manifest, preferred_manifest)
    write_tsv(args.output_dir / "12_fusion_isoform_exon_blocks.tsv.gz", block_rows,
              ["isoform_id", "block_index", "parental_side", "chromosome",
               "genomic_start", "genomic_end", "genomic_strand", "block_length",
               "transcript_start", "transcript_end", "is_fusion_facing"])
    write_tsv(args.output_dir / "12_fusion_isoform_structural_qc_failures.tsv.gz", failures)
    write_fasta(args.output_dir / "12_fusion_isoforms.structural_pass.fa.gz", fasta_records)

    summary = {
        "input_database": str(args.database.resolve()),
        "input_sequence_audit": str(args.sequence_audit.resolve()),
        "input_normal_annotation": str(args.normal_annotation.resolve())
            if args.normal_annotation.is_file() else None,
        "parameters": {
            "min_sequence_nt": args.min_sequence_nt,
            "min_arm_nt": args.min_arm_nt,
            "max_n_fraction": args.max_n_fraction,
        },
        "total_isoforms": len(manifest),
        "structural_pass": structural_pass,
        "structural_fail": len(failures),
        "exon_blocks_emitted": len(block_rows),
        "failure_reasons": dict(sorted(reason_counts.items())),
        "normal_tags": dict(sorted(tag_counts.items())),
        "sequence_semantics": "REFERENCE_GUIDED_EXON_CHAIN",
        "important_note": (
            "These are reference-projected exon-chain sequences. Structural PASS does not prove "
            "that an RNA molecule is full length and does not replace raw-read validation."
        ),
    }
    (args.output_dir / "12_prepare_functional_inputs.summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
