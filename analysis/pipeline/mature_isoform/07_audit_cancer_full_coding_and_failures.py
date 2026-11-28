#!/usr/bin/env python3
"""Audit coding-terminal coverage and reconstruction failures for a V4 run.

``DIRECT_FULL_CODING_CANDIDATE`` is deliberately conservative: an individual
clean, breakpoint-anchored raw read must cover a compatible CDS start of the
5-prime gene *and* a compatible CDS stop of the 3-prime gene.  It supports a
full coding-span claim, not a claim that RNA UTRs are full length.

The failure report distinguishes technical association/anchoring failures from
multi-chain evidence.  It never silently rescues an isoform by choosing an
arbitrary minority splice chain.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import re
from collections import Counter, defaultdict
from pathlib import Path


CIGAR = re.compile(r"(\d+)([MIDNSHP=X])")
ATTR = re.compile(r'([^;\s]+) "([^"]+)"')


def open_text(path: Path):
    return gzip.open(path, "rt", encoding="utf-8", newline="") if path.suffix == ".gz" else path.open("r", encoding="utf-8", newline="")


def parse_bp(value: str):
    chrom, pos, strand = value.rsplit(":", 2)
    return chrom, int(pos), strand


def chrom_equal(a: str, b: str) -> bool:
    return a.removeprefix("chr") == b.removeprefix("chr")


def blocks(pos1: int, cigar: str):
    ref = pos1 - 1
    start = ref
    answer = []
    for length, op in CIGAR.findall(cigar):
        length = int(length)
        if op in "M=X":
            ref += length
        elif op in "DN":
            if op == "N" and ref > start:
                answer.append((start, ref))
                start = ref + length
            ref += length
    if ref > start:
        answer.append((start, ref))
    return answer


def transcript_end_distance(exons, breakpoint: int, strand: str, side: str) -> int:
    # Genomic breakpoint is 1-based.  The transcript-facing boundary is the
    # 3' end of the left partner and 5' end of the right partner.
    if side == "left":
        ends = [end if strand == "+" else start + 1 for start, end in exons]
    else:
        ends = [start + 1 if strand == "+" else end for start, end in exons]
    return min(abs(x - breakpoint) for x in ends)


def covers(exons, coordinate: int) -> bool:
    return any(start <= coordinate - 1 < end for start, end in exons)


def load_cds_terminals(gtf: Path, genes: set[str]):
    by_tx = defaultdict(list)
    with open_text(gtf) as handle:
        for raw in handle:
            if not raw or raw.startswith("#"):
                continue
            fields = raw.rstrip("\n").split("\t")
            if len(fields) < 9 or fields[2] != "CDS":
                continue
            attrs = dict(ATTR.findall(fields[8]))
            gene = attrs.get("gene_name", "")
            if gene in genes:
                by_tx[(gene, attrs.get("transcript_id", ""), fields[0], fields[6])].append((int(fields[3]), int(fields[4])))
    result = defaultdict(list)
    for (gene, transcript, chrom, strand), parts in by_tx.items():
        coding_start = min(a for a, _ in parts) if strand == "+" else max(b for _, b in parts)
        coding_stop = max(b for _, b in parts) if strand == "+" else min(a for a, _ in parts)
        result[(gene, chrom, strand)].append((transcript, coding_start, coding_stop))
    return result


def write_tsv(path: Path, rows: list[dict], fields: list[str] | None = None):
    path.parent.mkdir(parents=True, exist_ok=True)
    if fields is None:
        fields = list(rows[0]) if rows else []
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


FAILURE_POLICY = {
    "NO_NR_MATCH": ("TECHNICAL_ASSOCIATION", "Reconcile HC feature IDs with retained CTAT NR metadata/read-support tables; do not infer a sequence."),
    "NO_UNIQUE_NR_MATCH": ("AMBIGUOUS_ASSOCIATION", "Resolve only with raw-read membership plus breakpoint/chain evidence; otherwise keep unsequenced."),
    "NO_CLEAN_SINGLE_JUNCTION_READ": ("READ_EVIDENCE_INSUFFICIENT", "Inspect read-level rejection reasons; a threshold relaxation alone is not a valid rescue."),
    "NO_DOMINANT_GENOMIC_EXON_CHAIN": ("MULTI_CHAIN_EVIDENCE", "Review modal-chain support; retain only a reproducible dominant chain, never choose a minority chain automatically."),
    "REFERENCE_EXTRACTION_FAILED": ("IMPLEMENTATION_OR_REFERENCE", "Check reference contig naming/index and breakpoint coordinates; rerun after correction."),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--gtf", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--anchor-tolerance", type=int, default=100)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    audit_path = args.run_dir / "06_reference_projected_isoform_audit.tsv.gz"
    with open_text(audit_path) as handle:
        iso_rows = list(csv.DictReader(handle, delimiter="\t"))
    passed = [r for r in iso_rows if r.get("status") == "PASS"]
    genes = {r["left_gene"] for r in passed if r.get("left_gene")} | {r["right_gene"] for r in passed if r.get("right_gene")}
    terms = load_cds_terminals(args.gtf, genes)

    # A key includes breakpoints because an NR identifier can occur in more than
    # one HC feature association.
    targets = {}
    for row in passed:
        key = (row["sample_id"], row.get("nr_isoform_id", ""), row["left_breakpoint"], row["right_breakpoint"])
        targets[key] = row

    clean_by_sample = defaultdict(lambda: defaultdict(set))
    rejected_by_failure = defaultdict(Counter)
    failure_keys = {(r["sample_id"], r.get("nr_isoform_id", ""), r["left_breakpoint"], r["right_breakpoint"]): r
                    for r in iso_rows if r.get("status") == "FAILED" and r.get("nr_isoform_id")}

    for checkpoint in sorted((args.run_dir / "checkpoints").glob("*")):
        sample = checkpoint.name
        read_path = checkpoint / "read_audit.tsv.gz"
        if not read_path.is_file():
            continue
        with open_text(read_path) as handle:
            for row in csv.DictReader(handle, delimiter="\t"):
                key = (sample, row.get("nr_isoform_id", ""), row.get("left_breakpoint", ""), row.get("right_breakpoint", ""))
                if row.get("status") == "PASS" and key in targets:
                    clean_by_sample[sample][key].add(row["raw_id"])
                elif key in failure_keys:
                    rejected_by_failure[failure_keys[key].get("reason", "UNSPECIFIED")][row.get("reason", "UNSPECIFIED")] += 1

    coding_rows = []
    by_iso = defaultdict(Counter)
    for sample, key_to_reads in clean_by_sample.items():
        sam = args.run_dir / "checkpoints" / sample / f"{sample}.fusion_reads.hg38.sam"
        alignments = defaultdict(list)
        with sam.open("r", encoding="utf-8", errors="replace") as handle:
            for raw in handle:
                if raw.startswith("@"):
                    continue
                fields = raw.rstrip("\n").split("\t")
                if len(fields) >= 6 and fields[2] != "*":
                    alignments[fields[0]].append((fields[2], blocks(int(fields[3]), fields[5])))
        for key, raw_ids in key_to_reads.items():
            row = targets[key]
            lc, lp, ls = parse_bp(row["left_breakpoint"])
            rc, rp, rs = parse_bp(row["right_breakpoint"])
            left_terms = terms[(row["left_gene"], lc, ls)]
            right_terms = terms[(row["right_gene"], rc, rs)]
            for raw_id in sorted(raw_ids):
                aln = alignments.get(raw_id, [])
                left = [(chrom, exon_blocks) for chrom, exon_blocks in aln if chrom_equal(chrom, lc) and exon_blocks and transcript_end_distance(exon_blocks, lp, ls, "left") <= args.anchor_tolerance]
                right = [(chrom, exon_blocks) for chrom, exon_blocks in aln if chrom_equal(chrom, rc) and exon_blocks and transcript_end_distance(exon_blocks, rp, rs, "right") <= args.anchor_tolerance]
                if not left or not right:
                    state = "CLEAN_READ_ALIGNMENT_NOT_RECOVERED"
                    left_tx = right_tx = []
                else:
                    left_blocks = min(left, key=lambda x: transcript_end_distance(x[1], lp, ls, "left"))[1]
                    right_blocks = min(right, key=lambda x: transcript_end_distance(x[1], rp, rs, "right"))[1]
                    left_tx = [tx for tx, start, _ in left_terms if covers(left_blocks, start)]
                    right_tx = [tx for tx, _, stop in right_terms if covers(right_blocks, stop)]
                    state = ("DIRECT_FULL_CODING_CANDIDATE" if left_tx and right_tx else
                             "FIVE_PRIME_CODING_PARTIAL" if not left_tx and right_tx else
                             "THREE_PRIME_CODING_PARTIAL" if left_tx and not right_tx else
                             "BOTH_CODING_PARTIAL")
                coding_rows.append({"sample_id": sample, "feature_id": row["feature_id"], "nr_isoform_id": key[1],
                                    "fusion_name": row["fusion_name"], "left_gene": row["left_gene"], "right_gene": row["right_gene"],
                                    "left_breakpoint": row["left_breakpoint"], "right_breakpoint": row["right_breakpoint"],
                                    "raw_id": raw_id, "coding_terminal_status": state,
                                    "left_cds_start_transcripts": ";".join(left_tx), "right_cds_stop_transcripts": ";".join(right_tx)})
                by_iso[(sample, row["feature_id"])][state] += 1

    iso_coding = []
    for row in passed:
        counts = by_iso[(row["sample_id"], row["feature_id"])]
        direct = counts["DIRECT_FULL_CODING_CANDIDATE"]
        iso_coding.append({"sample_id": row["sample_id"], "feature_id": row["feature_id"], "fusion_name": row["fusion_name"],
                           "nr_isoform_id": row.get("nr_isoform_id", ""), "sequence_class": row.get("sequence_class", ""),
                           "clean_support_reads": row.get("clean_support_reads", ""), "modal_chain_support_reads": row.get("modal_chain_support_reads", ""),
                           "direct_full_coding_reads": direct, "coding_status": "DIRECT_FULL_CODING_CANDIDATE" if direct else "NO_DIRECT_FULL_CODING_READ",
                           "five_prime_partial_reads": counts["FIVE_PRIME_CODING_PARTIAL"], "three_prime_partial_reads": counts["THREE_PRIME_CODING_PARTIAL"],
                           "both_partial_reads": counts["BOTH_CODING_PARTIAL"]})

    failure_rows = []
    for reason, count in Counter(r.get("reason", "UNSPECIFIED") for r in iso_rows if r.get("status") == "FAILED").most_common():
        category, action = FAILURE_POLICY.get(reason, ("OTHER", "Inspect the corresponding audit rows before any rescue decision."))
        failure_rows.append({"failure_reason": reason, "failed_isoform_calls": count, "category": category, "resolution_assessment": action})
    read_rejections = [{"failed_isoform_reason": failure, "read_rejection_reason": reason, "read_count": count}
                       for failure, counts in sorted(rejected_by_failure.items()) for reason, count in counts.most_common()]
    chain_rows = []
    for row in iso_rows:
        if row.get("reason") == "NO_DOMINANT_GENOMIC_EXON_CHAIN":
            fraction = float(row.get("modal_chain_fraction") or 0)
            modal = int(row.get("modal_chain_support_reads") or 0)
            tier = "REVIEWABLE_NEAR_DOMINANT" if fraction >= 0.4 and modal >= 3 else "NO_AUTOMATIC_RESCUE"
            chain_rows.append({"sample_id": row["sample_id"], "feature_id": row["feature_id"], "fusion_name": row["fusion_name"],
                               "nr_isoform_id": row.get("nr_isoform_id", ""), "clean_support_reads": row.get("clean_support_reads", ""),
                               "modal_chain_support_reads": modal, "modal_chain_fraction": fraction, "review_tier": tier})

    write_tsv(args.output_dir / "read_level_coding_terminal_audit.tsv", coding_rows)
    write_tsv(args.output_dir / "isoform_level_coding_terminal_summary.tsv", iso_coding)
    write_tsv(args.output_dir / "failure_resolution_assessment.tsv", failure_rows)
    write_tsv(args.output_dir / "failed_read_rejection_reasons.tsv", read_rejections)
    write_tsv(args.output_dir / "no_dominant_chain_review.tsv", chain_rows)
    summary = {"all_sample_level_calls": len(iso_rows), "passed_sample_level_sequences": len(passed),
               "failed_sample_level_calls": len(iso_rows) - len(passed),
               "read_coding_terminal_status": dict(Counter(r["coding_terminal_status"] for r in coding_rows)),
               "isoforms_with_direct_full_coding_read": sum(r["direct_full_coding_reads"] > 0 for r in iso_coding),
               "full_length_rna_claim": "not made; direct full coding reads establish CDS-span evidence only"}
    (args.output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
