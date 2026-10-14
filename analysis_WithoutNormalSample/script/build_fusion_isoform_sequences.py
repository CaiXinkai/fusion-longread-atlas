#!/usr/bin/env python3
"""Fast reference-assisted full-length fusion isoform reconstruction.

Inputs are the step-01 HC sample calls and each sample's retained CTAT
``fusion_isoforms.nr.fa``/``nr_metadata.tsv``.  All HC NR sequences are aligned
to a matching annotated transcriptome in one minimap2 invocation.  For each
fusion side the best compatible reference transcript is selected.  The exact
standardized hg38 breakpoint is then projected to a strand-aware transcript
offset: the 5' sequence ends at the last retained breakpoint base and the 3'
sequence starts at the first retained breakpoint base.  Alignment endpoints
select candidate transcripts but are never used as fusion cut coordinates.
This follows the reference-transcript exon-repair principle while avoiding
per-read BLAST and repeated GTF scans.

The output is an annotation-assisted prediction.  Tied transcript choices are
retained in the audit and labelled AMBIGUOUS rather than silently asserted to
be uniquely proven.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import re
import subprocess
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path


ATTR_RE = re.compile(r'\s*([^;\s]+)\s+"([^"]*)"\s*;?')


def clean(value) -> str:
    return "" if value is None else str(value).strip()


def strip_version(value: str) -> str:
    return re.sub(r"\.\d+$", "", clean(value))


def open_text(path: Path, mode: str = "rt"):
    if str(path).endswith(".gz"):
        return gzip.open(path, mode, encoding="utf-8", newline="")
    return path.open(mode.replace("t", ""), encoding="utf-8", newline="")


def parse_attrs(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    tags = []
    for key, value in ATTR_RE.findall(text):
        if key == "tag":
            tags.append(value)
        else:
            result[key] = value
    result["tags"] = ",".join(tags)
    return result


def read_fasta(path: Path) -> dict[str, str]:
    records: dict[str, list[str]] = {}
    name = ""
    with open_text(path) as handle:
        for raw in handle:
            line = raw.strip()
            if not line:
                continue
            if line.startswith(">"):
                name = line[1:].split()[0]
                # CTAT NR identifiers precede optional pipe-delimited metadata.
                if name.startswith("CTATLRF_"):
                    name = name.split("|", 1)[0]
                records.setdefault(name, [])
            elif name:
                records[name].append(line.upper())
    return {key: "".join(value) for key, value in records.items()}


def read_annotated_transcriptome(path: Path, alias_to_tx: dict[str, str]) -> dict[str, str]:
    """Stream the transcriptome and retain only fusion-partner transcripts."""
    result: dict[str, str] = {}
    tid = ""
    parts: list[str] = []
    with open_text(path) as handle:
        for raw in handle:
            line = raw.strip()
            if not line:
                continue
            if line.startswith(">"):
                if tid and tid not in result:
                    result[tid] = "".join(parts)
                tid = resolve_target(line[1:].split()[0], alias_to_tx)
                parts = []
            elif tid:
                parts.append(line.upper())
    if tid and tid not in result:
        result[tid] = "".join(parts)
    return result


def wrap(sequence: str, width: int = 80):
    for start in range(0, len(sequence), width):
        yield sequence[start:start + width]


def standardize_read_sequence(sequence: str) -> tuple[str, dict]:
    """Normalize a CTAT NR sequence without changing its biological content."""
    normalized = re.sub(r"\s+", "", clean(sequence)).upper().replace("U", "T")
    invalid = sorted(set(re.sub(r"[ACGTN]", "", normalized)))
    n_count = normalized.count("N")
    metrics = {
        "sequence_length": len(normalized),
        "n_count": n_count,
        "n_fraction": f"{n_count / len(normalized):.6f}" if normalized else "",
        "invalid_bases": "".join(invalid),
        "sequence_sha256": hashlib.sha256(normalized.encode()).hexdigest() if normalized else "",
    }
    return normalized, metrics


def integer(value, default: int = 0) -> int:
    try:
        return int(float(clean(value).replace(",", "")))
    except (TypeError, ValueError):
        return default


def parse_breakpoint(value: str):
    chrom, pos, strand = clean(value).rsplit(":", 2)
    return chrom.removeprefix("chr"), int(pos.replace(",", "")), strand


def breakpoint_close(a: str, b: str, tolerance: int = 5) -> bool:
    try:
        ca, pa, sa = parse_breakpoint(a); cb, pb, sb = parse_breakpoint(b)
        return ca == cb and sa == sb and abs(pa - pb) <= tolerance
    except Exception:
        return False


def normalize_junction_chain(value: str) -> str:
    """Normalize harmless junction-chain spelling without losing coordinates."""
    text = clean(value).upper().replace("CHR", "")
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"(?<=\d),(?=\d)", "", text)
    text = text.replace("=>", ">").replace("->", ">")
    return re.sub(r"[;|]+", ";", text).strip(";")


def find_one(directory: Path, patterns: list[str]) -> Path | None:
    for pattern in patterns:
        matches = sorted(directory.glob(pattern))
        if matches:
            return matches[0]
    return None


def load_hc(path: Path, selected_samples: set[str]) -> dict[str, list[dict]]:
    result: dict[str, list[dict]] = defaultdict(list)
    with open_text(path) as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            sample = clean(row.get("sample_id"))
            if selected_samples and sample not in selected_samples:
                continue
            if clean(row.get("feature_level")) not in {"", "isoform"}:
                continue
            if clean(row.get("main_analysis_eligible_after_step01")).upper() == "FALSE":
                continue
            parts = clean(row.get("breakpoint_id") or row.get("event_id")).split("|")
            if len(parts) >= 5:
                row.setdefault("left_breakpoint", parts[3]); row.setdefault("right_breakpoint", parts[4])
                row["left_breakpoint"] = row.get("left_breakpoint") or parts[3]
                row["right_breakpoint"] = row.get("right_breakpoint") or parts[4]
            result[sample].append(row)
    return result


def match_hc(hc: dict, rows: list[dict], tolerance: int = 5):
    fields = ("fusion_name", "left_breakpoint", "right_breakpoint", "splice_type", "internal_junction_chain")
    exact = [r for r in rows if all(clean(r.get(k)) == clean(hc.get(k)) for k in fields)]
    if len(exact) == 1:
        return exact[0], "EXACT"
    core = ("fusion_name", "left_breakpoint", "right_breakpoint", "splice_type")
    candidates = [r for r in rows if all(clean(r.get(k)) == clean(hc.get(k)) for k in core)]
    if len(candidates) == 1:
        return candidates[0], "CHAIN_TEXT_DIFFERED"
    hc_chain = normalize_junction_chain(hc.get("internal_junction_chain", ""))
    normalized = [r for r in candidates if hc_chain and
                  normalize_junction_chain(r.get("internal_junction_chain", "")) == hc_chain]
    if len(normalized) == 1:
        return normalized[0], "NORMALIZED_JUNCTION_CHAIN"
    fuzzy = [r for r in rows if clean(r.get("fusion_name")) == clean(hc.get("fusion_name"))
             and clean(r.get("splice_type")) == clean(hc.get("splice_type"))
             and breakpoint_close(r.get("left_breakpoint", ""), hc.get("left_breakpoint", ""), tolerance)
             and breakpoint_close(r.get("right_breakpoint", ""), hc.get("right_breakpoint", ""), tolerance)]
    if len(fuzzy) == 1:
        return fuzzy[0], "FUZZY_BREAKPOINT"
    normalized = [r for r in fuzzy if hc_chain and
                  normalize_junction_chain(r.get("internal_junction_chain", "")) == hc_chain]
    if len(normalized) == 1:
        return normalized[0], "NORMALIZED_JUNCTION_CHAIN"
    return None, "NO_UNIQUE_NR_MATCH" if candidates or fuzzy else "NO_NR_MATCH"


@dataclass
class Transcript:
    transcript_id: str
    gene_id: str
    gene_name: str
    transcript_name: str
    chrom: str
    strand: str
    biotype: str = ""
    tags: set[str] = field(default_factory=set)
    exons: list[tuple[int, int]] = field(default_factory=list)

    def aliases(self):
        return {strip_version(x) for x in (self.transcript_id, self.transcript_name) if x}

    def gene_aliases(self):
        return {strip_version(x) for x in (self.gene_id, self.gene_name) if x}

    def ordered_exons(self):
        return sorted(set(self.exons), reverse=self.strand == "-")


def load_annotation(gtf: Path, wanted_genes: set[str]):
    txs: dict[str, Transcript] = {}
    with open_text(gtf) as handle:
        for raw in handle:
            if not raw or raw.startswith("#"):
                continue
            fields = raw.rstrip("\n").split("\t")
            if len(fields) != 9 or fields[2] not in {"transcript", "exon"}:
                continue
            attrs = parse_attrs(fields[8])
            gene_id = strip_version(attrs.get("gene_id", "")); gene_name = strip_version(attrs.get("gene_name", ""))
            if wanted_genes and gene_id not in wanted_genes and gene_name not in wanted_genes:
                continue
            tid = strip_version(attrs.get("transcript_id", ""))
            if not tid:
                continue
            tx = txs.get(tid)
            if tx is None:
                tx = Transcript(tid, gene_id, gene_name, strip_version(attrs.get("transcript_name", "")),
                                fields[0], fields[6],
                                clean(attrs.get("transcript_type") or attrs.get("transcript_biotype")),
                                set(clean(attrs.get("tags")).split(",")) - {""})
                txs[tid] = tx
            else:
                tx.tags.update(set(clean(attrs.get("tags")).split(",")) - {""})
            if fields[2] == "exon":
                tx.exons.append((int(fields[3]) - 1, int(fields[4])))
    alias_to_tx = {}
    gene_to_tx: dict[str, set[str]] = defaultdict(set)
    for tid, tx in txs.items():
        for alias in tx.aliases(): alias_to_tx[alias] = tid
        for alias in tx.gene_aliases(): gene_to_tx[alias].add(tid)
    return txs, alias_to_tx, gene_to_tx


def transcript_priority(tx: Transcript):
    tags = {x.lower() for x in tx.tags}
    return (
        int(any("mane_select" in x for x in tags)),
        int(any(x in {"ensembl_canonical", "gencode_primary"} for x in tags)),
        int(any(x.startswith("appris_principal") for x in tags)),
        int("basic" in tags), int(tx.biotype == "protein_coding"),
    )


def resolve_target(name: str, alias_to_tx: dict[str, str]) -> str:
    values = [name] + re.split(r"[|:]", name)
    for value in values:
        alias = strip_version(value)
        if alias in alias_to_tx:
            return alias_to_tx[alias]
    return ""


def exon_bounds_in_transcript(tx: Transcript):
    result = []
    offset = 0
    for exon in tx.ordered_exons():
        length = exon[1] - exon[0]
        result.append((offset, offset + length))
        offset += length
    return result


def containing_exon(bounds, position: int):
    if not bounds:
        return None
    position = max(0, position)
    for index, (start, end) in enumerate(bounds):
        if start <= position < end or (position == end and index == len(bounds) - 1):
            return index
    return None


def breakpoint_transcript_offset(tx: Transcript, breakpoint: str, side: str,
                                 tolerance: int = 5):
    """Map a 1-based genomic fusion breakpoint to a transcript boundary.

    CTAT reports the last retained genomic base for the left partner and the
    first retained genomic base for the right partner.  Returned offsets are
    zero-based inter-base coordinates suitable for ``sequence[:offset]`` and
    ``sequence[offset:]``.  This mapping is strand aware and, unlike the old
    alignment-end heuristic, is determined by the standardized hg38
    breakpoint itself.
    """
    if side not in {"left", "right"}:
        raise ValueError(f"Unknown fusion side: {side}")
    try:
        chrom, pos1, strand = parse_breakpoint(breakpoint)
    except Exception:
        return None
    if not contig_equal(tx.chrom, chrom) or strand != tx.strand:
        return None
    pos0 = pos1 - 1
    candidates = []
    transcript_prefix = 0
    for start, end in tx.ordered_exons():
        if start <= pos0 < end:
            projected = pos0
            distance = 0
        elif pos0 < start:
            projected = start
            distance = start - pos0
        else:
            projected = end - 1
            distance = pos0 - (end - 1)
        if distance <= tolerance:
            if tx.strand == "+":
                base_offset = transcript_prefix + projected - start
            else:
                base_offset = transcript_prefix + end - 1 - projected
            boundary = base_offset + (1 if side == "left" else 0)
            candidates.append((distance, abs(projected - pos0), boundary,
                               projected + 1 - pos1, (start, end)))
        transcript_prefix += end - start
    if not candidates:
        return None
    distance, _, boundary, shift, exon = min(candidates)
    return {"offset": boundary, "genomic_shift": shift,
            "distance": distance, "exon": exon}


def contig_equal(a: str, b: str) -> bool:
    return clean(a).removeprefix("chr") == clean(b).removeprefix("chr")


def breakpoint_compatible_transcripts(gene: str, breakpoint: str, gene_to_tx,
                                      txs, tolerance: int) -> tuple[set[str], str]:
    """Return partner transcripts whose genomic exon contains the breakpoint.

    If no annotated exon contains the coordinate, retain all transcripts for
    that already-known partner gene rather than silently losing the event.
    """
    all_ids = set(gene_to_tx.get(gene, set()))
    if not all_ids:
        return set(), "GENE_NOT_IN_ANNOTATION"
    try:
        chrom, pos, strand = parse_breakpoint(breakpoint)
        pos0 = pos - 1
    except Exception:
        return all_ids, "UNPARSED_BREAKPOINT_GENE_FALLBACK"
    compatible = set()
    for tid in all_ids:
        tx = txs.get(tid)
        if tx is None or not contig_equal(tx.chrom, chrom):
            continue
        if strand in {"+", "-"} and tx.strand != strand:
            continue
        if any(start - tolerance <= pos0 < end + tolerance for start, end in tx.exons):
            compatible.add(tid)
    return (compatible, "BREAKPOINT_EXON_RESTRICTED") if compatible else (
        all_ids, "NO_BREAKPOINT_EXON_GENE_FALLBACK"
    )


def pair_is_coherent(left_hit: dict, right_hit: dict) -> bool:
    if left_hit["strand"] != right_hit["strand"]:
        return False
    if left_hit["strand"] == "+":
        return left_hit["qstart"] < right_hit["qstart"]
    return left_hit["qstart"] > right_hit["qstart"]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--metadata-root", type=Path, required=True)
    parser.add_argument("--hc-isoform-calls", type=Path, required=True)
    parser.add_argument("--sample-list", type=Path)
    parser.add_argument("--transcriptome-fasta", type=Path, required=True,
                        help="GENCODE transcript FASTA matching --annotation-gtf")
    parser.add_argument("--transcriptome-index", type=Path,
                        help="Persistent minimap2 index; created if absent")
    parser.add_argument("--annotation-gtf", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--minimap2", default="minimap2")
    parser.add_argument("--threads", type=int, default=16)
    parser.add_argument("--min-side-bases", type=int, default=80)
    parser.add_argument("--min-identity", type=float, default=0.85)
    parser.add_argument("--max-secondary", type=int, default=30)
    parser.add_argument("--breakpoint-tolerance", type=int, default=5)
    parser.add_argument("--targeted-workers", type=int, default=8,
                        help="Parallel one-thread minimap2 jobs for partner-specific rescue")
    parser.add_argument("--skip-targeted-rescue", action="store_true",
                        help="Disable partner/breakpoint-restricted rescue of initial failures")
    args = parser.parse_args()
    for path in (args.metadata_root, args.hc_isoform_calls, args.transcriptome_fasta, args.annotation_gtf):
        if not path.exists(): parser.error(f"Not found: {path}")
    args.output_dir.mkdir(parents=True, exist_ok=True)

    selected_samples = set()
    if args.sample_list:
        with open_text(args.sample_list) as handle:
            selected_samples = {clean(r.get("sample_id")) for r in csv.DictReader(handle, delimiter="\t")}
    hc_by_sample = load_hc(args.hc_isoform_calls, selected_samples)
    wanted_genes = {strip_version(r.get(k, "")) for rows in hc_by_sample.values() for r in rows
                    for k in ("left_gene", "right_gene") if clean(r.get(k))}
    print(f"Loading annotation for {len(wanted_genes):,} fusion-partner genes...", flush=True)
    txs, alias_to_tx, gene_to_tx = load_annotation(args.annotation_gtf, wanted_genes)
    transcript_sequences = read_annotated_transcriptome(args.transcriptome_fasta, alias_to_tx)
    print(f"Loaded {len(txs):,} transcript models and {len(transcript_sequences):,} matching sequences", flush=True)

    query_records = []
    audit = []
    query_info = {}
    qnumber = 0
    for sample, hc_rows in hc_by_sample.items():
        core = args.metadata_root / sample / "core"
        metadata = find_one(core, [f"{sample}.fusion_isoforms.nr_metadata.tsv", "*fusion_isoforms.nr_metadata.tsv"])
        nr_fasta = find_one(core, [f"{sample}.fusion_isoforms.nr.fa", "*fusion_isoforms.nr.fa"])
        if not metadata or not nr_fasta:
            for hc in hc_rows:
                audit.append({"feature_id": hc.get("feature_id", ""), "sample_id": sample,
                              "status": "FAILED", "reason": "MISSING_NR_INPUT"})
            continue
        with open_text(metadata) as handle:
            nr_rows = list(csv.DictReader(handle, delimiter="\t"))
        sequences = read_fasta(nr_fasta)
        for hc in hc_rows:
            nr, rule = match_hc(hc, nr_rows, args.breakpoint_tolerance)
            if nr is None:
                audit.append({"feature_id": hc.get("feature_id", ""), "sample_id": sample,
                              "status": "FAILED", "reason": rule})
                continue
            nrid = clean(nr.get("nr_isoform_id")); sequence = sequences.get(nrid, "")
            if not sequence:
                audit.append({"feature_id": hc.get("feature_id", ""), "sample_id": sample,
                              "nr_isoform_id": nrid, "status": "FAILED", "reason": "NR_SEQUENCE_NOT_FOUND"})
                continue
            qnumber += 1; qid = f"Q{qnumber:08d}"
            query_records.append((qid, sequence))
            query_info[qid] = {**hc, "sample_id": sample, "nr_isoform_id": nrid,
                               "association_rule": rule, "read_sequence_length": len(sequence)}

    query_fasta = args.output_dir / "hc_nr_queries.fa"
    with query_fasta.open("w", encoding="utf-8") as out:
        for name, sequence in query_records:
            out.write(f">{name}\n" + "\n".join(wrap(sequence)) + "\n")
    index = args.transcriptome_index or args.output_dir / "transcriptome.mmi"
    if not index.is_file():
        subprocess.run([args.minimap2, "-d", str(index), str(args.transcriptome_fasta)], check=True)
    paf = args.output_dir / "hc_nr_to_transcriptome.paf"
    command = [args.minimap2, "-x", "map-ont", "-c", "--secondary=yes", "-N", str(args.max_secondary),
               "-t", str(args.threads), str(index), str(query_fasta)]
    print("+ " + " ".join(command), flush=True)
    with paf.open("w", encoding="utf-8") as out:
        subprocess.run(command, check=True, stdout=out)

    hits: dict[str, list[dict]] = defaultdict(list)
    with paf.open(encoding="utf-8") as handle:
        for raw in handle:
            f = raw.rstrip("\n").split("\t")
            if len(f) < 12: continue
            tid = resolve_target(f[5], alias_to_tx)
            if not tid or tid not in txs: continue
            nmatch, alen = int(f[9]), int(f[10])
            identity = nmatch / alen if alen else 0
            if alen < args.min_side_bases or identity < args.min_identity: continue
            hits[f[0]].append({"tid": tid, "qstart": int(f[2]), "qend": int(f[3]), "strand": f[4],
                               "tstart": int(f[7]), "tend": int(f[8]), "nmatch": nmatch,
                               "alen": alen, "identity": identity, "mapq": int(f[11])})

    def side_candidates(qid: str, info: dict):
        result = {}
        modes = {}
        specifications = (
            ("left", strip_version(info.get("left_gene", "")), info.get("left_breakpoint", "")),
            ("right", strip_version(info.get("right_gene", "")), info.get("right_breakpoint", "")),
        )
        for side, gene, breakpoint in specifications:
            allowed, mode = breakpoint_compatible_transcripts(
                gene, breakpoint, gene_to_tx, txs, args.breakpoint_tolerance
            )
            modes[side] = mode
            candidates = []
            for hit in hits.get(qid, []):
                if hit["tid"] not in allowed or hit["tid"] not in transcript_sequences:
                    continue
                tx = txs[hit["tid"]]
                rank = (hit["nmatch"], round(hit["identity"], 6), hit["mapq"], *transcript_priority(tx))
                candidates.append((rank, hit, tx))
            candidates.sort(key=lambda x: (x[0], x[2].transcript_id), reverse=True)
            result[side] = candidates
        return result, modes

    def coherent_pairs(side_hits):
        pairs = []
        for left in side_hits.get("left", []):
            for right in side_hits.get("right", []):
                if not pair_is_coherent(left[1], right[1]):
                    continue
                evidence_rank = (
                    left[1]["nmatch"] + right[1]["nmatch"],
                    round(min(left[1]["identity"], right[1]["identity"]), 6),
                    round(left[1]["identity"] + right[1]["identity"], 6),
                    left[1]["mapq"] + right[1]["mapq"],
                    *transcript_priority(left[2]), *transcript_priority(right[2]),
                )
                pairs.append((evidence_rank, left, right))
        pairs.sort(key=lambda x: (x[0], x[1][2].transcript_id, x[2][2].transcript_id), reverse=True)
        return pairs

    targeted_task_queries = defaultdict(set)
    if not args.skip_targeted_rescue:
        for qid, _ in query_records:
            info = query_info[qid]
            side_hits, _ = side_candidates(qid, info)
            if side_hits["left"] and side_hits["right"] and coherent_pairs(side_hits):
                continue
            for side, gene_key, breakpoint_key in (
                ("left", "left_gene", "left_breakpoint"),
                ("right", "right_gene", "right_breakpoint"),
            ):
                gene = strip_version(info.get(gene_key, ""))
                allowed, _ = breakpoint_compatible_transcripts(
                    gene, info.get(breakpoint_key, ""), gene_to_tx, txs, args.breakpoint_tolerance
                )
                if allowed:
                    targeted_task_queries[(gene, tuple(sorted(allowed)))].add(qid)

    targeted_hits_added = 0
    targeted_jobs = len(targeted_task_queries)
    if targeted_jobs:
        targeted_dir = args.output_dir / "targeted_partner_rescue"
        targeted_dir.mkdir(parents=True, exist_ok=True)
        query_sequence = dict(query_records)

        def run_targeted_job(job_number, key, qids):
            gene, tids = key
            stem = f"J{job_number:06d}"
            target_path = targeted_dir / f"{stem}.targets.fa"
            query_path = targeted_dir / f"{stem}.queries.fa"
            paf_path = targeted_dir / f"{stem}.paf"
            with target_path.open("w", encoding="utf-8") as out:
                for tid in tids:
                    sequence = transcript_sequences.get(tid, "")
                    if sequence:
                        out.write(f">{tid}\n" + "\n".join(wrap(sequence)) + "\n")
            with query_path.open("w", encoding="utf-8") as out:
                for qid in sorted(qids):
                    out.write(f">{qid}\n" + "\n".join(wrap(query_sequence[qid])) + "\n")
            max_secondary = max(10, len(tids) + 2)
            command = [args.minimap2, "-x", "map-ont", "-c", "--secondary=yes",
                       "-N", str(max_secondary), "-t", "1", str(target_path), str(query_path)]
            with paf_path.open("w", encoding="utf-8") as out:
                process = subprocess.run(command, stdout=out, stderr=subprocess.PIPE, text=True)
            if process.returncode:
                raise RuntimeError(f"Targeted minimap2 failed for {gene}: {process.stderr[-2000:]}")
            recovered = []
            with paf_path.open(encoding="utf-8") as handle:
                for raw in handle:
                    f = raw.rstrip("\n").split("\t")
                    if len(f) < 12:
                        continue
                    tid = resolve_target(f[5], alias_to_tx)
                    if not tid or tid not in tids:
                        continue
                    nmatch, alen = int(f[9]), int(f[10])
                    identity = nmatch / alen if alen else 0.0
                    if alen < args.min_side_bases or identity < args.min_identity:
                        continue
                    recovered.append((f[0], {"tid": tid, "qstart": int(f[2]), "qend": int(f[3]),
                                             "strand": f[4], "tstart": int(f[7]), "tend": int(f[8]),
                                             "nmatch": nmatch, "alen": alen, "identity": identity,
                                             "mapq": int(f[11]), "source": "TARGETED_PARTNER_RESCUE"}))
            target_path.unlink(missing_ok=True); query_path.unlink(missing_ok=True); paf_path.unlink(missing_ok=True)
            return recovered

        workers = max(1, min(args.targeted_workers, args.threads, targeted_jobs))
        print(f"Targeted partner rescue: {targeted_jobs:,} gene/breakpoint transcript sets; {workers} workers", flush=True)
        futures = {}
        with ThreadPoolExecutor(max_workers=workers) as executor:
            for number, (key, qids) in enumerate(targeted_task_queries.items(), 1):
                futures[executor.submit(run_targeted_job, number, key, qids)] = key
            for future in as_completed(futures):
                for qid, hit in future.result():
                    signature = (hit["tid"], hit["qstart"], hit["qend"], hit["strand"],
                                 hit["tstart"], hit["tend"])
                    existing = {(x["tid"], x["qstart"], x["qend"], x["strand"],
                                 x["tstart"], x["tend"]) for x in hits.get(qid, [])}
                    if signature not in existing:
                        hits[qid].append(hit)
                        targeted_hits_added += 1

    completed = []
    read_derived = []
    candidates_out = []
    for qid, raw_sequence in query_records:
        info = query_info[qid]
        left_gene = strip_version(info.get("left_gene", "")); right_gene = strip_version(info.get("right_gene", ""))
        side_hits, restriction_modes = side_candidates(qid, info)
        for side, gene in (("left", left_gene), ("right", right_gene)):
            candidates = side_hits[side]
            for rank, hit, tx in candidates:
                candidates_out.append({"query_id": qid, "feature_id": info.get("feature_id", ""),
                    "sample_id": info["sample_id"], "side": side, "gene": gene,
                    "transcript_id": tx.transcript_id, "rank": repr(rank), "identity": f"{hit['identity']:.6f}",
                    "aligned_bases": hit["alen"], "qstart": hit["qstart"], "qend": hit["qend"],
                    "tstart": hit["tstart"], "tend": hit["tend"],
                    "alignment_source": hit.get("source", "GLOBAL_TRANSCRIPTOME"),
                    "transcript_restriction": restriction_modes[side]})
        base = {"feature_id": info.get("feature_id", ""), "sample_id": info["sample_id"],
                "nr_isoform_id": info["nr_isoform_id"], "fusion_name": info.get("fusion_name", ""),
                "left_breakpoint": info.get("left_breakpoint", ""),
                "right_breakpoint": info.get("right_breakpoint", ""),
                "splice_type": info.get("splice_type", ""),
                "internal_junction_chain": info.get("internal_junction_chain", ""),
                "association_rule": info["association_rule"], "read_sequence_length": info["read_sequence_length"],
                "left_transcript_restriction": restriction_modes["left"],
                "right_transcript_restriction": restriction_modes["right"]}
        if not side_hits["left"] or not side_hits["right"]:
            missing_sides = [s for s in ("left", "right") if not side_hits[s]]
            missing = ",".join(s.upper() for s in missing_sides)
            reason = f"NO_{missing}_TRANSCRIPT_ALIGNMENT"
            sequence, metrics = standardize_read_sequence(raw_sequence)
            if not sequence or metrics["invalid_bases"]:
                audit.append({**base, **metrics, "status": "FAILED", "reason":
                              "EMPTY_NR_SEQUENCE" if not sequence else "READ_DERIVED_INVALID_BASES",
                              "reference_completion_status": "FAILED",
                              "sequence_available": "FALSE"})
                continue
            if missing_sides == ["left"]:
                cls = "READ_DERIVED_NO_LEFT_TRANSCRIPT_ALIGNMENT"
                supported_side = "right"
            elif missing_sides == ["right"]:
                cls = "READ_DERIVED_NO_RIGHT_TRANSCRIPT_ALIGNMENT"
                supported_side = "left"
            else:
                cls = "READ_DERIVED_NO_BOTH_TRANSCRIPT_ALIGNMENT"
                supported_side = "none"
            audit.append({**base, **metrics, "status": "READ_DERIVED", "reason": reason,
                          "sequence_class": cls, "sequence_available": "TRUE",
                          "sequence_source": "CTAT_FUSION_ISOFORMS_NR",
                          "reference_completion_status": "FAILED",
                          "reference_supported_side": supported_side,
                          "five_prime_completion": "UNRESOLVED" if "left" in missing_sides else "REFERENCE_COMPATIBLE",
                          "three_prime_completion": "UNRESOLVED" if "right" in missing_sides else "REFERENCE_COMPATIBLE",
                          "junction_offset": "", "junction_offset_status": "UNRESOLVED"})
            header = (f"feature_id={info.get('feature_id','')}|sample={info['sample_id']}|nr={info['nr_isoform_id']}"
                      f"|fusion={info.get('fusion_name','')}|class={cls}|sequence_source=CTAT_NR"
                      f"|five_prime_completion={'UNRESOLVED' if 'left' in missing_sides else 'REFERENCE_COMPATIBLE'}"
                      f"|three_prime_completion={'UNRESOLVED' if 'right' in missing_sides else 'REFERENCE_COMPATIBLE'}"
                      f"|junction_offset=NA")
            support = integer(info.get("sample_support_reads"))
            read_derived.append((header, sequence, info, (support, len(sequence))))
            continue
        pairs = coherent_pairs(side_hits)
        if not pairs:
            same_orientation = any(left[1]["strand"] == right[1]["strand"]
                                   for left in side_hits["left"] for right in side_hits["right"])
            reason = "INCONSISTENT_PARTNER_ORDER" if same_orientation else "INCONSISTENT_QUERY_ORIENTATION"
            audit.append({**base, "status": "FAILED", "reason": reason,
                          "sequence_available": "FALSE", "reference_completion_status": "FAILED"})
            continue

        # A transcript pair is publishable only if the standardized genomic
        # breakpoints can be projected onto both transcript models.  Alignment
        # endpoints are evidence for transcript choice, never sequence cut
        # coordinates.
        mapped_pairs = []
        for pair in pairs:
            _, candidate_left, candidate_right = pair
            left_map = breakpoint_transcript_offset(
                candidate_left[2], info.get("left_breakpoint", ""), "left",
                args.breakpoint_tolerance)
            right_map = breakpoint_transcript_offset(
                candidate_right[2], info.get("right_breakpoint", ""), "right",
                args.breakpoint_tolerance)
            if left_map and right_map:
                mapped_pairs.append((pair, left_map, right_map))
        if not mapped_pairs:
            sequence, metrics = standardize_read_sequence(raw_sequence)
            if not sequence or metrics["invalid_bases"]:
                audit.append({**base, **metrics, "status": "FAILED",
                              "reason": "BREAKPOINT_NOT_MAPPABLE_AND_INVALID_NR_SEQUENCE",
                              "sequence_available": "FALSE",
                              "reference_completion_status": "FAILED"})
                continue
            cls = "READ_DERIVED_BREAKPOINT_NOT_MAPPABLE"
            audit.append({**base, **metrics, "status": "READ_DERIVED",
                          "reason": "BREAKPOINT_NOT_MAPPABLE_TO_SELECTED_TRANSCRIPTS",
                          "sequence_class": cls, "sequence_available": "TRUE",
                          "sequence_source": "CTAT_FUSION_ISOFORMS_NR",
                          "reference_completion_status": "FAILED",
                          "reference_supported_side": "none",
                          "five_prime_completion": "UNRESOLVED",
                          "three_prime_completion": "UNRESOLVED",
                          "junction_offset": "", "junction_offset_status": "UNRESOLVED"})
            header = (f"feature_id={info.get('feature_id','')}|sample={info['sample_id']}"
                      f"|nr={info['nr_isoform_id']}|fusion={info.get('fusion_name','')}"
                      f"|class={cls}|sequence_source=CTAT_NR"
                      f"|five_prime_completion=UNRESOLVED|three_prime_completion=UNRESOLVED"
                      f"|junction_offset=NA")
            support = integer(info.get("sample_support_reads"))
            read_derived.append((header, sequence, info, (support, len(sequence))))
            continue

        (pair_rank, left, right), left_map, right_map = mapped_pairs[0]
        left_rank, left_hit, left_tx = left
        right_rank, right_hit, right_tx = right
        left_offset = left_map["offset"]
        right_offset = right_map["offset"]
        left_sequence = transcript_sequences[left_tx.transcript_id]
        right_sequence = transcript_sequences[right_tx.transcript_id]
        if not (0 < left_offset <= len(left_sequence) and
                0 <= right_offset < len(right_sequence)):
            audit.append({**base, "status": "FAILED",
                          "reason": "BREAKPOINT_TRANSCRIPT_OFFSET_OUT_OF_RANGE",
                          "sequence_available": "FALSE"})
            continue
        left_seq = left_sequence[:left_offset]
        right_seq = right_sequence[right_offset:]
        sequence = left_seq + right_seq
        left_ties = sum(x[0] == left_rank for x in side_hits["left"])
        right_ties = sum(x[0] == right_rank for x in side_hits["right"])
        pair_ties = sum(x[0][0] == pair_rank for x in mapped_pairs)
        cls = "AMBIGUOUS_REFERENCE_COMPLETION" if left_ties > 1 or right_ties > 1 or pair_ties > 1 else "REFERENCE_COMPLETED_FULL_LENGTH"
        selection_method = ("TARGETED_COHERENT_PAIR_RESCUE"
                            if left_hit.get("source") == "TARGETED_PARTNER_RESCUE"
                            or right_hit.get("source") == "TARGETED_PARTNER_RESCUE"
                            else "GLOBAL_COHERENT_PAIR")
        audit.append({**base, "status": "PASS", "reason": "", "sequence_class": cls,
            "sequence_available": "TRUE", "sequence_source": "GENCODE_REFERENCE_GUIDED",
            "reference_completion_status": "PASS", "junction_offset_status": "RESOLVED",
            "five_prime_completion": "REFERENCE_COMPLETED", "three_prime_completion": "REFERENCE_COMPLETED",
            "left_transcript_id": left_tx.transcript_id, "right_transcript_id": right_tx.transcript_id,
            "left_top_tie_count": left_ties, "right_top_tie_count": right_ties,
            "coherent_pair_tie_count": pair_ties, "transcript_pair_selection_method": selection_method,
            "left_identity": f"{left_hit['identity']:.6f}", "right_identity": f"{right_hit['identity']:.6f}",
            "sequence_cut_method": "STANDARDIZED_GENOMIC_BREAKPOINT_PROJECTION",
            "left_breakpoint_transcript_offset": left_offset,
            "right_breakpoint_transcript_offset": right_offset,
            "left_breakpoint_projection_shift": left_map["genomic_shift"],
            "right_breakpoint_projection_shift": right_map["genomic_shift"],
            "left_sequence_bases": len(left_seq), "right_sequence_bases": len(right_seq),
            "full_length_bases": len(sequence), "junction_offset": len(left_seq)})
        header = (f"feature_id={info.get('feature_id','')}|sample={info['sample_id']}|nr={info['nr_isoform_id']}"
                  f"|fusion={info.get('fusion_name','')}|class={cls}|left_tx={left_tx.transcript_id}"
                  f"|right_tx={right_tx.transcript_id}|junction_offset={len(left_seq)}")
        completed.append((header, sequence, info, left_hit["nmatch"] + right_hit["nmatch"]))

    fields = sorted({key for row in audit for key in row})
    with gzip.open(args.output_dir / "fusion_isoform_sequence_audit.tsv.gz", "wt", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=fields, delimiter="\t", extrasaction="ignore", lineterminator="\n")
        writer.writeheader(); writer.writerows(audit)
    cfields = ["query_id", "feature_id", "sample_id", "side", "gene", "transcript_id", "rank",
               "identity", "aligned_bases", "qstart", "qend", "tstart", "tend",
               "alignment_source", "transcript_restriction"]
    with gzip.open(args.output_dir / "fusion_isoform_transcript_candidates.tsv.gz", "wt", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=cfields, delimiter="\t", lineterminator="\n")
        writer.writeheader(); writer.writerows(candidates_out)
    with gzip.open(args.output_dir / "fusion_isoform_sequences.sample_level.fa.gz", "wt", encoding="utf-8") as out:
        for header, sequence, _, _ in completed:
            out.write(">" + header + "\n" + "\n".join(wrap(sequence)) + "\n")
    with gzip.open(args.output_dir / "fusion_isoform_sequences.read_derived.sample_level.fa.gz", "wt", encoding="utf-8") as out:
        for header, sequence, _, _ in read_derived:
            out.write(">" + header + "\n" + "\n".join(wrap(sequence)) + "\n")
    with gzip.open(args.output_dir / "fusion_isoform_sequences.all_available.sample_level.fa.gz", "wt", encoding="utf-8") as out:
        for header, sequence, _, _ in completed + read_derived:
            out.write(">" + header + "\n" + "\n".join(wrap(sequence)) + "\n")
    best = {}
    for record in completed:
        feature = record[2].get("feature_id", "")
        if feature not in best or record[3] > best[feature][3]: best[feature] = record
    with gzip.open(args.output_dir / "fusion_isoform_sequences.best_unique.fa.gz", "wt", encoding="utf-8") as out:
        for header, sequence, _, _ in best.values():
            out.write(">" + header + "\n" + "\n".join(wrap(sequence)) + "\n")
    best_read_derived = {}
    for record in read_derived:
        feature = record[2].get("feature_id", "")
        if feature not in best_read_derived or record[3] > best_read_derived[feature][3]:
            best_read_derived[feature] = record
    best_available = dict(best)
    for feature, record in best_read_derived.items():
        # A reference-guided reconstruction always outranks a read-derived
        # sequence for the same standardized isoform.
        best_available.setdefault(feature, record)
    with gzip.open(args.output_dir / "fusion_isoform_sequences.best_available_unique.fa.gz", "wt", encoding="utf-8") as out:
        for header, sequence, _, _ in best_available.values():
            out.write(">" + header + "\n" + "\n".join(wrap(sequence)) + "\n")
    summary = {"hc_calls": sum(len(x) for x in hc_by_sample.values()), "queries": len(query_records),
               "sample_level_sequences": len(completed), "best_unique_sequences": len(best),
               "read_derived_sample_level_sequences": len(read_derived),
               "read_derived_unique_sequences": len(best_read_derived),
               "all_available_sample_level_sequences": len(completed) + len(read_derived),
               "best_available_unique_sequences": len(best_available),
               "targeted_rescue_jobs": targeted_jobs,
               "targeted_hits_added": targeted_hits_added,
               "pair_selection_methods": dict(Counter(r.get("transcript_pair_selection_method", "")
                                                      for r in audit if r.get("transcript_pair_selection_method"))),
               "status": dict(Counter(r.get("status", "") for r in audit)),
               "classes": dict(Counter(r.get("sequence_class", "") for r in audit if r.get("sequence_class"))),
               "failure_reasons": dict(Counter(r.get("reason", "") for r in audit if r.get("reason"))),
               "hard_failure_reasons": dict(Counter(r.get("reason", "") for r in audit
                                                    if r.get("status") == "FAILED" and r.get("reason")))}
    (args.output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
