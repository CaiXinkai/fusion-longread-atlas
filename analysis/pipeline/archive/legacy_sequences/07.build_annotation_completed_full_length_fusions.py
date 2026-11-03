#!/usr/bin/env python3
"""Build annotation-completed full-length fusion RNA sequences after step 06.

Step 06 publishes the most defensible sequence directly supported by long-read
alignments: a GRCh38 projection over the *observed read span*.  This step adds a
separate, explicitly predicted product.  It follows the interval-extraction and
partner-merging principle used by exon-repair workflows:

1. read the genomic exon blocks and breakpoints accepted by step 06;
2. find reference transcripts compatible with the observed splice chain;
3. complete only the unobserved 5' end of the left partner and the unobserved
   3' end of the right partner;
4. extract strand-aware exon intervals from the matching GRCh38 FASTA;
5. concatenate left and right partner sequences exactly once.

Observed blocks are never replaced by annotation.  For non-reference splice
isoforms, novel observed junctions are retained and annotation is used only for
terminal completion.  Ambiguous transcript choices are reported rather than
silently presented as uniquely proven full-length RNA.

The output sequence is therefore ``ANNOTATION_COMPLETED_FULL_LENGTH`` and must
not be described as a directly read-supported full-length molecule.

Inputs
------
* 06_best_hc_isoform_reference_sequence_audit.tsv.gz (recommended), or the
  sample-level step-06 audit;
* the uncompressed GRCh38 FASTA used by step 06 and its ``.fai``;
* a matching GENCODE/Ensembl GTF.

No pandas, pysam, gffread, bedtools, or seqkit package is required.  BED output
is emitted for full auditability and can be independently reproduced with
``bedtools getfasta -s``.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path


csv.field_size_limit(100_000_000)
ATTR_RE = re.compile(r'\s*([^;\s]+)\s+"([^"]*)"\s*;?')

AUDIT_FIELDS = [
    "isoform_key", "feature_id", "sample_id", "nr_isoform_id", "fusion_name",
    "left_gene", "right_gene", "left_breakpoint", "right_breakpoint",
    "projected_left_breakpoint", "projected_right_breakpoint",
    "splice_type", "step06_sequence_class", "step06_projection_method", "left_transcript_id",
    "right_transcript_id", "left_transcript_name", "right_transcript_name",
    "left_candidate_count", "right_candidate_count", "left_top_tie_count",
    "right_top_tie_count", "left_observed_junctions", "right_observed_junctions",
    "left_matched_junctions", "right_matched_junctions", "left_completion_bases",
    "right_completion_bases", "observed_span_bases", "full_length_bases",
    "junction_offset", "completion_class", "left_full_blocks",
    "right_full_blocks", "status", "reason",
]

CANDIDATE_FIELDS = [
    "isoform_key", "side", "gene", "transcript_id", "transcript_name",
    "transcript_biotype", "tags", "junctions_observed", "junctions_matched",
    "junction_match_fraction", "terminal_anchor_overlap", "priority_rank",
    "selected", "top_rank_tie", "reason",
]


def open_text(path: Path, mode: str = "rt"):
    if str(path).endswith(".gz"):
        return gzip.open(path, mode, encoding="utf-8", newline="")
    return path.open(mode.replace("t", ""), encoding="utf-8", newline="")


def clean(value) -> str:
    return "" if value is None else str(value).strip()


def strip_version(value: str) -> str:
    return re.sub(r"\.\d+$", "", clean(value))


def parse_attrs(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    tags: list[str] = []
    for match in ATTR_RE.finditer(text):
        key, value = match.group(1), match.group(2)
        if key == "tag":
            tags.append(value)
        else:
            result[key] = value
    if tags:
        result["tags"] = ",".join(tags)
    return result


def parse_breakpoint(value: str) -> tuple[str, int, str]:
    chrom, pos, strand = clean(value).rsplit(":", 2)
    return chrom, int(pos.replace(",", "")), strand


def parse_blocks(value: str) -> list[tuple[str, int, int, str]]:
    blocks = []
    for item in clean(value).split(";"):
        if not item:
            continue
        chrom, span, strand = item.rsplit(":", 2)
        start, end = span.split("-", 1)
        blocks.append((chrom, int(start) - 1, int(end), strand))
    return blocks


def revcomp(seq: str) -> str:
    return seq.translate(str.maketrans("ACGTNacgtn", "TGCANtgcan"))[::-1]


def wrap(seq: str, width: int = 80):
    for start in range(0, len(seq), width):
        yield seq[start:start + width]


def contig_equal(a: str, b: str) -> bool:
    return a.removeprefix("chr") == b.removeprefix("chr")


def interval_overlap(a: tuple[int, int], b: tuple[int, int]) -> int:
    return max(0, min(a[1], b[1]) - max(a[0], b[0]))


class FastaIndex:
    """Random access to an uncompressed FASTA using its samtools .fai."""

    def __init__(self, fasta: Path):
        self.fasta = fasta
        fai = Path(str(fasta) + ".fai")
        if not fai.is_file():
            raise FileNotFoundError(f"Missing {fai}; run: samtools faidx {fasta}")
        self.index: dict[str, tuple[int, int, int, int]] = {}
        with fai.open(encoding="utf-8") as handle:
            for line in handle:
                fields = line.rstrip("\n").split("\t")
                if len(fields) >= 5:
                    self.index[fields[0]] = tuple(map(int, fields[1:5]))
        self.handle = fasta.open("rb")

    def close(self):
        self.handle.close()

    def resolve_contig(self, chrom: str) -> str:
        if chrom in self.index:
            return chrom
        alt = chrom[3:] if chrom.startswith("chr") else "chr" + chrom
        if alt in self.index:
            return alt
        raise KeyError(f"Reference contig not found: {chrom}")

    def fetch(self, chrom: str, start0: int, end0: int) -> str:
        chrom = self.resolve_contig(chrom)
        length, offset, line_bases, line_width = self.index[chrom]
        start0, end0 = max(0, start0), min(length, end0)
        if end0 <= start0:
            return ""
        first = offset + (start0 // line_bases) * line_width + start0 % line_bases
        last = offset + ((end0 - 1) // line_bases) * line_width + (end0 - 1) % line_bases + 1
        self.handle.seek(first)
        return re.sub(rb"\s+", b"", self.handle.read(last - first)).decode().upper()


@dataclass
class Transcript:
    transcript_id: str
    gene_id: str
    gene_name: str
    chrom: str
    strand: str
    transcript_name: str = ""
    biotype: str = ""
    tags: set[str] = field(default_factory=set)
    tsl: int = 99
    exons: list[tuple[int, int]] = field(default_factory=list)  # 0-based half-open

    def ordered_exons(self) -> list[tuple[int, int]]:
        return sorted(set(self.exons), reverse=(self.strand == "-"))

    def aliases(self) -> set[str]:
        return {x for x in (self.gene_name, self.gene_id, strip_version(self.gene_id)) if x}


@dataclass
class Candidate:
    transcript: Transcript
    observed_junctions: int
    matched_junctions: int
    terminal_index: int
    terminal_overlap: int
    rank: tuple
    full_blocks: list[tuple[int, int]]


def transcript_junctions(exons: list[tuple[int, int]], strand: str) -> list[tuple[int, int]]:
    ordered = sorted(exons, reverse=(strand == "-"))
    result = []
    for previous, following in zip(ordered, ordered[1:]):
        if strand == "+":
            result.append((previous[1], following[0] + 1))
        else:
            result.append((previous[0] + 1, following[1]))
    return result


def observed_junctions(blocks: list[tuple[str, int, int, str]]) -> list[tuple[int, int]]:
    if len(blocks) < 2:
        return []
    strand = blocks[0][3]
    intervals = [(x[1], x[2]) for x in blocks]
    return transcript_junctions(intervals, strand)


def junction_match_count(observed, annotated, tolerance: int) -> int:
    return sum(any(abs(a-c) <= tolerance and abs(b-d) <= tolerance for c, d in annotated) for a, b in observed)


def transcript_priority(tx: Transcript) -> tuple[int, int, int, int, int, int, str]:
    tags_lower = {x.lower() for x in tx.tags}
    mane = int(any("mane_select" in x for x in tags_lower))
    primary = int(any(x in {"gencode_primary", "ensembl_canonical"} for x in tags_lower))
    basic = int("basic" in tags_lower or "gencode_basic" in tags_lower)
    appris = int(any(x.startswith("appris_principal") for x in tags_lower))
    protein = int(tx.biotype == "protein_coding")
    # Higher tuples are better.  A lower transcript support level is better.
    return mane, primary, basic, appris, protein, -tx.tsl, tx.transcript_id


def merge_overlapping_in_order(blocks: list[tuple[int, int]], strand: str) -> list[tuple[int, int]]:
    genomic = sorted(set(blocks))
    merged: list[list[int]] = []
    for start, end in genomic:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    result = [(a, b) for a, b in merged]
    return list(reversed(result)) if strand == "-" else result


def complete_blocks(tx: Transcript, observed, side: str, terminal_index: int) -> list[tuple[int, int]]:
    """Preserve observed blocks and add only unobserved terminal annotation."""
    obs = [(x[1], x[2]) for x in observed]
    exons = tx.ordered_exons()
    if side == "left":
        # Left fusion partner: annotation before the read's 5' boundary.
        additions = exons[:terminal_index]
        exon = exons[terminal_index]
        first = obs[0]
        if tx.strand == "+":
            additions = additions + [(exon[0], first[0])]
        else:
            additions = additions + [(first[1], exon[1])]
        combined = additions + obs
    else:
        # Right fusion partner: annotation after the read's 3' boundary.
        exon = exons[terminal_index]
        last = obs[-1]
        if tx.strand == "+":
            additions = [(last[1], exon[1])] + exons[terminal_index + 1:]
        else:
            additions = [(exon[0], last[0])] + exons[terminal_index + 1:]
        combined = obs + additions
    combined = [(a, b) for a, b in combined if b > a]
    return merge_overlapping_in_order(combined, tx.strand)


def find_candidates(
    transcripts: list[Transcript], gene: str, bp: tuple[str, int, str], observed,
    side: str, splice_type: str, tolerance: int, min_novel_match_fraction: float,
) -> list[Candidate]:
    chrom, _, strand = bp
    obs_junctions = observed_junctions(observed)
    terminal_obs = (observed[0][1], observed[0][2]) if side == "left" else (observed[-1][1], observed[-1][2])
    candidates = []
    for tx in transcripts:
        if gene not in tx.aliases() or tx.strand != strand or not contig_equal(tx.chrom, chrom):
            continue
        exons = tx.ordered_exons()
        overlaps = [(interval_overlap(terminal_obs, exon), i) for i, exon in enumerate(exons)]
        overlap, terminal_index = max(overlaps, default=(0, -1))
        if overlap <= 0:
            continue
        ann_junctions = transcript_junctions(exons, strand)
        matched = junction_match_count(obs_junctions, ann_junctions, tolerance)
        fraction = matched / len(obs_junctions) if obs_junctions else 1.0
        is_ref = clean(splice_type).upper() == "ONLY_REF_SPLICE"
        if is_ref and matched != len(obs_junctions):
            continue
        if not is_ref and obs_junctions and fraction < min_novel_match_fraction:
            continue
        full = complete_blocks(tx, observed, side, terminal_index)
        # Rank compatible structure before annotation labels.  transcript_id is
        # kept outside the biological part when testing top-rank ties.
        annotation_rank = transcript_priority(tx)
        rank = (matched, round(fraction, 6), overlap, *annotation_rank)
        candidates.append(Candidate(tx, len(obs_junctions), matched, terminal_index, overlap, rank, full))
    return sorted(candidates, key=lambda x: x.rank, reverse=True)


def rank_without_id(candidate: Candidate) -> tuple:
    return candidate.rank[:-1]


def parse_tsl(value: str) -> int:
    match = re.search(r"\d+", clean(value))
    return int(match.group()) if match else 99


def load_transcripts(gtf: Path, wanted_genes: set[str]) -> list[Transcript]:
    """Load only transcripts belonging to genes present in the step-06 audit."""
    txs: dict[str, Transcript] = {}
    with open_text(gtf) as handle:
        for line in handle:
            if not line or line.startswith("#"):
                continue
            fields = line.rstrip("\n").split("\t")
            if len(fields) != 9 or fields[2] not in {"transcript", "exon"}:
                continue
            attrs = parse_attrs(fields[8])
            gene_id = clean(attrs.get("gene_id")); gene_name = clean(attrs.get("gene_name"))
            aliases = {gene_id, strip_version(gene_id), gene_name}
            if not aliases.intersection(wanted_genes):
                continue
            transcript_id = clean(attrs.get("transcript_id"))
            if not transcript_id:
                continue
            tx = txs.get(transcript_id)
            if tx is None:
                tx = Transcript(
                    transcript_id=transcript_id, gene_id=gene_id, gene_name=gene_name,
                    chrom=fields[0], strand=fields[6],
                    transcript_name=clean(attrs.get("transcript_name")),
                    biotype=clean(attrs.get("transcript_type") or attrs.get("transcript_biotype")),
                    tags=set(clean(attrs.get("tags")).split(",")) - {""},
                    tsl=parse_tsl(attrs.get("transcript_support_level", "")),
                )
                txs[transcript_id] = tx
            else:
                tx.tags.update(set(clean(attrs.get("tags")).split(",")) - {""})
            if fields[2] == "exon":
                tx.exons.append((int(fields[3]) - 1, int(fields[4])))
    return [tx for tx in txs.values() if tx.exons]


def index_transcripts_by_gene(transcripts: list[Transcript]) -> dict[str, list[Transcript]]:
    """Index transcript models by every stable gene alias used by step 06.

    The previous implementation scanned every loaded transcript for both sides
    of every fusion isoform.  With thousands of fusion-partner genes this was
    the dominant CPU cost.  Gene indexing preserves the candidate-selection
    rules while limiting each lookup to the transcripts of one gene.
    """
    result: dict[str, list[Transcript]] = defaultdict(list)
    seen: dict[str, set[str]] = defaultdict(set)
    for tx in transcripts:
        for alias in tx.aliases():
            normalized = strip_version(alias)
            if tx.transcript_id not in seen[normalized]:
                result[normalized].append(tx)
                seen[normalized].add(tx.transcript_id)
    return dict(result)


def projected_sequence(ref: FastaIndex, chrom: str, blocks, strand: str) -> str:
    pieces = []
    for start, end in blocks:
        seq = ref.fetch(chrom, start, end)
        pieces.append(revcomp(seq) if strand == "-" else seq)
    return "".join(pieces)


def serialize_blocks(chrom: str, blocks, strand: str) -> str:
    return ";".join(f"{chrom}:{a + 1}-{b}:{strand}" for a, b in blocks)


def sequence_length(blocks) -> int:
    return sum(end - start for start, end in blocks)


def subtract_intervals(interval: tuple[int, int], masks: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Return parts of interval not covered by masks (all 0-based half-open)."""
    pieces = [interval]
    for mask_start, mask_end in sorted(masks):
        updated = []
        for start, end in pieces:
            if mask_end <= start or mask_start >= end:
                updated.append((start, end)); continue
            if start < mask_start:
                updated.append((start, mask_start))
            if mask_end < end:
                updated.append((mask_end, end))
        pieces = updated
    return [(a, b) for a, b in pieces if b > a]


def write_tsv(path: Path, fields: list[str], rows: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "wt", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader(); writer.writerows(rows)


def write_bed(path: Path, rows: list[tuple]):
    with gzip.open(path, "wt", encoding="utf-8", newline="") as out:
        out.write("#chrom\tstart\tend\tname\tscore\tstrand\n")
        for row in rows:
            out.write("\t".join(map(str, row)) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--step06-audit", type=Path, required=True,
                        help="Prefer 06_best_hc_isoform_reference_sequence_audit.tsv.gz")
    parser.add_argument("--reference-fasta", type=Path, required=True,
                        help="Same uncompressed GRCh38 FASTA used in step 06")
    parser.add_argument("--annotation-gtf", type=Path, required=True,
                        help="GENCODE/Ensembl GTF matching the reference FASTA")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--junction-tolerance", type=int, default=2)
    parser.add_argument("--min-novel-junction-match-fraction", type=float, default=0.50,
                        help="Annotated fraction required for INCL_NON_REF_SPLICE; novel junctions are retained")
    parser.add_argument("--allow-low-support-step06", action="store_true",
                        help="Also complete REFERENCE_PROJECTED_LOW_SUPPORT sequences")
    parser.add_argument("--allow-extended-anchor-rescue", action="store_true",
                        help="Also complete step-06 sequences whose chosen template uses a 21-100 bp rescued anchor")
    args = parser.parse_args()
    for path in (args.step06_audit, args.reference_fasta, args.annotation_gtf):
        if not path.is_file():
            parser.error(f"Not found: {path}")
    if not Path(str(args.reference_fasta) + ".fai").is_file():
        parser.error(f"Missing {args.reference_fasta}.fai; run samtools faidx first")
    args.output_dir.mkdir(parents=True, exist_ok=True)

    with open_text(args.step06_audit) as handle:
        input_rows = list(csv.DictReader(handle, delimiter="\t"))
    wanted = {strip_version(clean(r.get(k))) for r in input_rows for k in ("left_gene", "right_gene") if clean(r.get(k))}
    print(f"Loading annotation for {len(wanted)} fusion partner identifiers...", flush=True)
    transcripts = load_transcripts(args.annotation_gtf, wanted)
    transcripts_by_gene = index_transcripts_by_gene(transcripts)
    print(f"Loaded {len(transcripts):,} candidate transcript models across "
          f"{len(transcripts_by_gene):,} indexed gene identifiers", flush=True)

    ref = FastaIndex(args.reference_fasta)
    audit_rows: list[dict] = []
    candidate_rows: list[dict] = []
    fasta_rows: list[tuple[str, str]] = []
    bed_rows: list[tuple] = []
    try:
        for number, row in enumerate(input_rows, 1):
            feature_id = clean(row.get("feature_id"))
            isoform_key = hashlib.sha256(feature_id.encode()).hexdigest()[:20]
            base = {
                "isoform_key": isoform_key, "feature_id": feature_id,
                "sample_id": clean(row.get("sample_id")), "nr_isoform_id": clean(row.get("nr_isoform_id")),
                "fusion_name": clean(row.get("fusion_name")), "left_gene": strip_version(clean(row.get("left_gene"))),
                "right_gene": strip_version(clean(row.get("right_gene"))),
                "left_breakpoint": clean(row.get("left_breakpoint")),
                "right_breakpoint": clean(row.get("right_breakpoint")),
                "projected_left_breakpoint": clean(row.get("projected_left_breakpoint")),
                "projected_right_breakpoint": clean(row.get("projected_right_breakpoint")),
                "splice_type": clean(row.get("splice_type")),
                "step06_sequence_class": clean(row.get("sequence_class")),
                "step06_projection_method": clean(row.get("projection_method")),
            }
            if clean(row.get("status")) != "PASS":
                audit_rows.append({**base, "status": "SKIP", "reason": "STEP06_NOT_PASS"}); continue
            if base["step06_sequence_class"] != "HQ_REFERENCE_PROJECTED" and not args.allow_low_support_step06:
                audit_rows.append({**base, "status": "SKIP", "reason": "STEP06_NOT_HQ"}); continue
            if (base["step06_projection_method"].startswith("REPRODUCIBLE_EXTENDED_ANCHOR_RESCUE")
                    and not args.allow_extended_anchor_rescue):
                audit_rows.append({**base, "status": "SKIP", "reason": "STEP06_EXTENDED_ANCHOR_NOT_ENABLED"}); continue
            try:
                left_bp = parse_breakpoint(base["projected_left_breakpoint"] or base["left_breakpoint"])
                right_bp = parse_breakpoint(base["projected_right_breakpoint"] or base["right_breakpoint"])
                left_obs = parse_blocks(row.get("left_blocks", "")); right_obs = parse_blocks(row.get("right_blocks", ""))
            except Exception as exc:
                audit_rows.append({**base, "status": "FAILED", "reason": f"BAD_STEP06_COORDINATES:{exc}"}); continue
            if not left_obs or not right_obs:
                audit_rows.append({**base, "status": "FAILED", "reason": "EMPTY_STEP06_BLOCKS"}); continue

            left_models = transcripts_by_gene.get(strip_version(base["left_gene"]), [])
            right_models = transcripts_by_gene.get(strip_version(base["right_gene"]), [])
            left_candidates = find_candidates(left_models, base["left_gene"], left_bp, left_obs, "left",
                                              base["splice_type"], args.junction_tolerance,
                                              args.min_novel_junction_match_fraction)
            right_candidates = find_candidates(right_models, base["right_gene"], right_bp, right_obs, "right",
                                               base["splice_type"], args.junction_tolerance,
                                               args.min_novel_junction_match_fraction)
            base["left_candidate_count"] = len(left_candidates); base["right_candidate_count"] = len(right_candidates)
            selected = {"left": left_candidates[0] if left_candidates else None,
                        "right": right_candidates[0] if right_candidates else None}
            for side, candidates in (("left", left_candidates), ("right", right_candidates)):
                top_rank = rank_without_id(candidates[0]) if candidates else None
                for candidate in candidates:
                    fraction = candidate.matched_junctions / candidate.observed_junctions if candidate.observed_junctions else 1.0
                    candidate_rows.append({
                        "isoform_key": isoform_key, "side": side,
                        "gene": base[f"{side}_gene"], "transcript_id": candidate.transcript.transcript_id,
                        "transcript_name": candidate.transcript.transcript_name,
                        "transcript_biotype": candidate.transcript.biotype,
                        "tags": ",".join(sorted(candidate.transcript.tags)),
                        "junctions_observed": candidate.observed_junctions,
                        "junctions_matched": candidate.matched_junctions,
                        "junction_match_fraction": f"{fraction:.6f}",
                        "terminal_anchor_overlap": candidate.terminal_overlap,
                        "priority_rank": repr(candidate.rank),
                        "selected": str(candidate is selected[side]).upper(),
                        "top_rank_tie": str(rank_without_id(candidate) == top_rank).upper(),
                        "reason": "",
                    })
            if not left_candidates or not right_candidates:
                missing = ",".join(side for side, candidates in (("LEFT", left_candidates), ("RIGHT", right_candidates)) if not candidates)
                audit_rows.append({**base, "status": "FAILED", "reason": f"NO_COMPATIBLE_{missing}_TRANSCRIPT"}); continue

            left, right = left_candidates[0], right_candidates[0]
            left_ties = sum(rank_without_id(x) == rank_without_id(left) for x in left_candidates)
            right_ties = sum(rank_without_id(x) == rank_without_id(right) for x in right_candidates)
            left_seq = projected_sequence(ref, left_bp[0], left.full_blocks, left_bp[2])
            right_seq = projected_sequence(ref, right_bp[0], right.full_blocks, right_bp[2])
            sequence = left_seq + right_seq
            observed_bases = sequence_length([(x[1], x[2]) for x in left_obs + right_obs])
            left_observed_bases = sequence_length([(x[1], x[2]) for x in left_obs])
            right_observed_bases = sequence_length([(x[1], x[2]) for x in right_obs])
            left_added = max(0, len(left_seq) - left_observed_bases)
            right_added = max(0, len(right_seq) - right_observed_bases)
            is_novel = base["splice_type"].upper() != "ONLY_REF_SPLICE"
            ambiguous = left_ties > 1 or right_ties > 1
            if ambiguous:
                completion_class = "ANNOTATION_COMPLETED_AMBIGUOUS_TRANSCRIPT"
            elif is_novel:
                completion_class = "ANNOTATION_COMPLETED_NOVEL_SPLICE"
            else:
                completion_class = "ANNOTATION_COMPLETED_FULL_LENGTH"
            base.update({
                "left_transcript_id": left.transcript.transcript_id,
                "right_transcript_id": right.transcript.transcript_id,
                "left_transcript_name": left.transcript.transcript_name,
                "right_transcript_name": right.transcript.transcript_name,
                "left_top_tie_count": left_ties, "right_top_tie_count": right_ties,
                "left_observed_junctions": left.observed_junctions,
                "right_observed_junctions": right.observed_junctions,
                "left_matched_junctions": left.matched_junctions,
                "right_matched_junctions": right.matched_junctions,
                "left_completion_bases": left_added, "right_completion_bases": right_added,
                "observed_span_bases": observed_bases, "full_length_bases": len(sequence),
                "junction_offset": len(left_seq), "completion_class": completion_class,
                "left_full_blocks": serialize_blocks(left_bp[0], left.full_blocks, left_bp[2]),
                "right_full_blocks": serialize_blocks(right_bp[0], right.full_blocks, right_bp[2]),
                "status": "PASS", "reason": "MULTIPLE_TOP_RANK_TRANSCRIPTS" if ambiguous else "",
            })
            audit_rows.append(base)
            header = (f"isoform_key={isoform_key}|fusion={base['fusion_name']}|class={completion_class}"
                      f"|left_tx={left.transcript.transcript_id}|right_tx={right.transcript.transcript_id}"
                      f"|junction_offset={len(left_seq)}|observed_bases={observed_bases}"
                      f"|left_added={left_added}|right_added={right_added}")
            fasta_rows.append((header, sequence))
            for side, chrom, strand, blocks, observed in (
                ("left", left_bp[0], left_bp[2], left.full_blocks, {(x[1], x[2]) for x in left_obs}),
                ("right", right_bp[0], right_bp[2], right.full_blocks, {(x[1], x[2]) for x in right_obs}),
            ):
                # Write provenance segments rather than only merged exons.  If
                # annotation extends an observed terminal exon, the two parts
                # remain visibly distinguishable in BED and genome browsers.
                observed_list = sorted(observed)
                part_number = 0
                for exon_number, (start, end) in enumerate(blocks, 1):
                    for obs_start, obs_end in observed_list:
                        a, b = max(start, obs_start), min(end, obs_end)
                        if b > a:
                            part_number += 1
                            name = f"{isoform_key}|{side}|part{part_number}|exon{exon_number}|observed"
                            bed_rows.append((chrom, a, b, name, 0, strand))
                    for a, b in subtract_intervals((start, end), observed_list):
                        part_number += 1
                        name = f"{isoform_key}|{side}|part{part_number}|exon{exon_number}|annotation_completed"
                        bed_rows.append((chrom, a, b, name, 0, strand))
            if number % 1000 == 0:
                print(f"Processed {number:,}/{len(input_rows):,} step-06 isoforms", flush=True)
    finally:
        ref.close()

    write_tsv(args.output_dir / "07_annotation_completion_audit.tsv.gz", AUDIT_FIELDS, audit_rows)
    write_tsv(args.output_dir / "07_compatible_transcript_candidates.tsv.gz", CANDIDATE_FIELDS, candidate_rows)
    write_bed(args.output_dir / "07_full_length_exon_segments.bed.gz", bed_rows)
    with gzip.open(args.output_dir / "07_annotation_completed_full_length_fusions.fa.gz", "wt", encoding="utf-8") as out:
        for header, sequence in fasta_rows:
            out.write(">" + header + "\n"); out.write("\n".join(wrap(sequence)) + "\n")
    counts = Counter(row.get("completion_class") or row.get("reason") or row.get("status") for row in audit_rows)
    summary = {
        "input_isoforms": len(input_rows), "completed_sequences": len(fasta_rows),
        "candidate_transcript_records": len(candidate_rows), "classes": dict(counts),
        "candidate_lookup": "GENE_INDEXED",
        "loaded_transcript_models": len(transcripts),
        "indexed_gene_identifiers": len(transcripts_by_gene),
        "reference_fasta": str(args.reference_fasta), "annotation_gtf": str(args.annotation_gtf),
    }
    (args.output_dir / "07_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
