#!/usr/bin/env python3
"""Build terminal-aware, reference-projected fusion coding candidates.

This is deliberately restricted to reads which, individually, cover the CDS
start of the 5' partner and the CDS stop of the 3' partner according to the
terminal audit.  Output sequences are reference-projected mature RNA spans:
they are suitable for an observed *full coding span* ORF analysis, but are not
claimed to contain complete 5'/3' UTRs.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import re
from collections import defaultdict
from pathlib import Path

CIGAR = re.compile(r"(\d+)([MIDNSHP=X])")


def open_text(path: Path):
    return gzip.open(path, "rt", encoding="utf-8", newline="") if str(path).endswith(".gz") else path.open(encoding="utf-8", newline="")


def parse_bp(value: str):
    chrom, position, strand = value.rsplit(":", 2)
    return chrom, int(position), strand


def normal_chromosome(value: str) -> str:
    return value.removeprefix("chr")


def cigar_blocks(position_1based: int, cigar: str):
    ref = position_1based - 1
    start = ref
    result = []
    for size, operation in CIGAR.findall(cigar):
        size = int(size)
        if operation in "M=X":
            ref += size
        elif operation in "DN":
            if operation == "N" and ref > start:
                result.append((start, ref))
                ref += size
                start = ref
                continue
            ref += size
    if ref > start:
        result.append((start, ref))
    return result


def trim_blocks(blocks, breakpoint: int, strand: str, side: str):
    """Keep transcript sequence up to (left) or from (right) the breakpoint."""
    result = []
    for start, end in blocks:
        if side == "left":
            if strand == "+":
                end = min(end, breakpoint)
            else:
                start = max(start, breakpoint - 1)
        else:
            if strand == "+":
                start = max(start, breakpoint - 1)
            else:
                end = min(end, breakpoint)
        if end > start:
            result.append((start, end))
    return result


class Fasta:
    def __init__(self, path: Path):
        self.path = path
        self.index = {}
        with path.open("rb") as handle:
            while True:
                offset = handle.tell()
                line = handle.readline()
                if not line:
                    break
                if line.startswith(b">"):
                    name = line[1:].split()[0].decode()
                    first = handle.tell()
                    sequence = handle.readline()
                    if not sequence:
                        continue
                    bases = len(sequence.rstrip(b"\r\n"))
                    width = len(sequence)
                    self.index[name] = (first, bases, width)

    def fetch(self, chrom: str, start: int, end: int) -> str:
        key = chrom if chrom in self.index else "chr" + chrom.removeprefix("chr")
        offset, bases, width = self.index[key]
        with self.path.open("rb") as handle:
            chunks = []
            position = start
            # A genomic block typically spans hundreds to thousands of bases.
            # Read contiguous stretches per FASTA line; doing one seek/open per
            # nucleotide makes a few hundred long reads effectively unusable.
            while position < end:
                line, column = divmod(position, bases)
                take = min(end - position, bases - column)
                handle.seek(offset + line * width + column)
                chunks.append(handle.read(take).decode())
                position += take
        return "".join(chunks)


def revcomp(sequence: str) -> str:
    return sequence.translate(str.maketrans("ACGTNacgtn", "TGCANtgcan"))[::-1]


def project(reference: Fasta, chrom: str, blocks, strand: str) -> str:
    ordered = blocks if strand == "+" else list(reversed(blocks))
    sequence = "".join(reference.fetch(chrom, start, end) for start, end in ordered)
    return sequence if strand == "+" else revcomp(sequence)


def load_sam(path: Path):
    result = defaultdict(list)
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if not line or line.startswith("@"):
                continue
            fields = line.rstrip("\n").split("\t")
            if len(fields) < 6 or fields[2] == "*":
                continue
            result[fields[0]].append((fields[2], int(fields[3]), fields[5], cigar_blocks(int(fields[3]), fields[5])))
    return result


def choose_alignment(alignments, chrom: str, breakpoint: int, strand: str, side: str):
    candidates = []
    for alignment in alignments:
        if normal_chromosome(alignment[0]) != normal_chromosome(chrom):
            continue
        blocks = alignment[3]
        if not blocks:
            continue
        observed = (max(end for _, end in blocks) if strand == "+" else min(start for start, _ in blocks) + 1) if side == "left" else (min(start for start, _ in blocks) + 1 if strand == "+" else max(end for _, end in blocks))
        distance = abs(observed - breakpoint)
        candidates.append((distance, alignment))
    return min(candidates, default=(None, None), key=lambda value: value[0])[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--terminal-audit", type=Path, required=True)
    parser.add_argument("--reference-fasta", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--fusion", default="EML4--ALK")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    direct = defaultdict(set)
    with open_text(args.terminal_audit) as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            if row.get("coding_terminal_status") == "DIRECT_FULL_CODING_CANDIDATE":
                direct[(row["sample_id"], row["nr_isoform_id"])].add(row["raw_id"])

    reference = Fasta(args.reference_fasta)
    candidates = defaultdict(list)
    provenance = []
    for (sample, nr_id), raw_ids in sorted(direct.items()):
        checkpoint = args.run_dir / "checkpoints" / sample
        isoform_path = checkpoint / "isoform_audit.tsv.gz"
        reads_path = checkpoint / "read_audit.tsv.gz"
        sam_path = checkpoint / f"{sample}.fusion_reads.hg38.sam"
        isoforms = {(row.get("nr_isoform_id"), row.get("fusion_name")): row for row in csv.DictReader(open_text(isoform_path), delimiter="\t")}
        iso = isoforms.get((nr_id, args.fusion))
        if not iso:
            continue
        left_chrom, left_bp, left_strand = parse_bp(iso["left_breakpoint"])
        right_chrom, right_bp, right_strand = parse_bp(iso["right_breakpoint"])
        read_rows = {(row.get("nr_isoform_id"), row.get("raw_id")): row for row in csv.DictReader(open_text(reads_path), delimiter="\t")}
        sam = load_sam(sam_path)
        for raw_id in sorted(raw_ids):
            audit = read_rows.get((nr_id, raw_id), {})
            left = choose_alignment(sam.get(raw_id, []), left_chrom, left_bp, left_strand, "left")
            right = choose_alignment(sam.get(raw_id, []), right_chrom, right_bp, right_strand, "right")
            if not left or not right:
                continue
            left_blocks = trim_blocks(left[3], left_bp, left_strand, "left")
            right_blocks = trim_blocks(right[3], right_bp, right_strand, "right")
            sequence = project(reference, left_chrom, left_blocks, left_strand) + project(reference, right_chrom, right_blocks, right_strand)
            if not sequence:
                continue
            chain = audit.get("chain_signature") or f"{left_chrom}:{left_bp}:{left_strand}|{right_chrom}:{right_bp}:{right_strand}"
            key = (iso["feature_id"], chain)
            candidates[key].append((sample, nr_id, raw_id, sequence, iso, audit))

    table = args.output_dir / "eml4_alk_full_coding_candidates.tsv"
    fasta = args.output_dir / "eml4_alk_full_coding_candidates.fa"
    evidence = args.output_dir / "eml4_alk_full_coding_candidate_read_support.tsv"
    fields = ["candidate_id", "fusion_name", "feature_id", "genomic_chain_signature", "supporting_direct_full_reads", "samples", "representative_sample", "representative_nr_isoform", "representative_raw_id", "sequence_length", "junction_offset", "sequence_class"]
    evidence_fields = ["candidate_id", "sample_id", "nr_isoform_id", "raw_id", "sequence_length", "feature_id", "genomic_chain_signature"]
    with table.open("w", encoding="utf-8", newline="") as tab, fasta.open("w", encoding="utf-8") as fa, evidence.open("w", encoding="utf-8", newline="") as ev:
        writer = csv.DictWriter(tab, fieldnames=fields, delimiter="\t", lineterminator="\n")
        evidence_writer = csv.DictWriter(ev, fieldnames=evidence_fields, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        evidence_writer.writeheader()
        for index, ((feature, chain), members) in enumerate(sorted(candidates.items()), 1):
            # All reads here cover both coding terminals.  The longest projected
            # span maximises observed UTR evidence without inventing sequence.
            sample, nr_id, raw_id, sequence, iso, audit = max(members, key=lambda item: (len(item[3]), item[0], item[2]))
            candidate_id = f"EML4_ALK_FULLCODING_{index:03d}"
            left_chrom, left_bp, left_strand = parse_bp(iso["left_breakpoint"])
            _, right_bp, _ = parse_bp(iso["right_breakpoint"])
            # breakpoint offset uses projected left span, never genomic distance.
            left_alignment = choose_alignment(load_sam(args.run_dir / "checkpoints" / sample / f"{sample}.fusion_reads.hg38.sam").get(raw_id, []), left_chrom, left_bp, left_strand, "left")
            offset = len(project(reference, left_chrom, trim_blocks(left_alignment[3], left_bp, left_strand, "left"), left_strand))
            row = {"candidate_id": candidate_id, "fusion_name": args.fusion, "feature_id": feature, "genomic_chain_signature": chain, "supporting_direct_full_reads": len(members), "samples": ";".join(sorted({member[0] for member in members})), "representative_sample": sample, "representative_nr_isoform": nr_id, "representative_raw_id": raw_id, "sequence_length": len(sequence), "junction_offset": offset, "sequence_class": "OBSERVED_FULL_CODING_SPAN_REFERENCE_PROJECTED"}
            writer.writerow(row)
            for member_sample, member_nr, member_raw, member_sequence, _, _ in members:
                evidence_writer.writerow({
                    "candidate_id": candidate_id,
                    "sample_id": member_sample,
                    "nr_isoform_id": member_nr,
                    "raw_id": member_raw,
                    "sequence_length": len(member_sequence),
                    "feature_id": feature,
                    "genomic_chain_signature": chain,
                })
            fa.write(">" + "|".join(f"{key}={value}" for key, value in row.items() if key not in {"genomic_chain_signature", "samples"}) + "\n")
            for pos in range(0, len(sequence), 80):
                fa.write(sequence[pos:pos + 80] + "\n")
    print({"direct_full_reads": sum(len(value) for value in candidates.values()), "candidate_sequences": len(candidates), "table": str(table), "fasta": str(fasta), "read_support": str(evidence)})


if __name__ == "__main__":
    main()
