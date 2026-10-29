#!/usr/bin/env python3
"""Select high-quality observed fusion isoform sequences for the cancer atlas.

The script links Step-01 high-confidence isoform sample calls to the existing
per-sample ``*.fusion_isoforms.nr.fa`` files.  When a companion NR metadata TSV
is present, its internal junction chain is used for exact isoform matching.
Ambiguous records are audited and are never assigned arbitrarily.

This step does not rerun CTAT-LR-fusion, infer sequence from hg38, or claim to
build a consensus without read-level base qualities/alignment.  It performs
sequence QC and chooses the best real read-supported candidate using structure
match quality, support, and agreement with peer lengths across samples.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import math
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path


BREAKPOINT_RE = re.compile(r"^(?:chr)?([^:]+):(\d+):([+-.])$")
JUNCTION_RE = re.compile(r"^.+:(\d+)->.+:(\d+):([+-.])/([+-.])$")


def clean(value):
    return "" if value is None else str(value).strip()


def integer(value):
    try:
        return int(float(clean(value) or 0))
    except ValueError:
        return 0


def normalise_breakpoint(value):
    value = clean(value)
    match = BREAKPOINT_RE.match(value)
    if not match:
        return value
    chrom, pos, strand = match.groups()
    return f"chr{chrom}:{int(pos)}:{strand}"


def breakpoint_parts(value):
    match = BREAKPOINT_RE.match(clean(value))
    if not match:
        return None
    chrom, pos, strand = match.groups()
    return chrom.removeprefix("chr"), int(pos), strand


def breakpoint_close(left, right, tolerance):
    a, b = breakpoint_parts(left), breakpoint_parts(right)
    return bool(a and b and a[0] == b[0] and a[2] == b[2] and abs(a[1] - b[1]) <= tolerance)


def normalise_chain(value):
    return ";".join(part.strip() for part in clean(value).split(";") if part.strip())


def junction_parts(value):
    parts = []
    for junction in normalise_chain(value).split(";"):
        if not junction:
            continue
        match = JUNCTION_RE.match(junction)
        if not match:
            return None
        left, right, left_strand, right_strand = match.groups()
        parts.append((int(left), int(right), left_strand, right_strand))
    return parts


def junction_chain_close(left, right, tolerance):
    a, b = junction_parts(left), junction_parts(right)
    if a is None or b is None or len(a) != len(b):
        return False
    return all(
        x[2:] == y[2:] and abs(x[0] - y[0]) <= tolerance and abs(x[1] - y[1]) <= tolerance
        for x, y in zip(a, b)
    )


def open_text(path, mode="rt"):
    return gzip.open(path, mode, encoding="utf-8", newline="") if str(path).endswith(".gz") else path.open(mode.replace("t", ""), encoding="utf-8", newline="")


def fasta_iter(path):
    header = None
    chunks = []
    with open_text(path) as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            if line.startswith(">"):
                if header is not None:
                    yield header, "".join(chunks).upper()
                header, chunks = line[1:].strip(), []
            else:
                chunks.append(line)
        if header is not None:
            yield header, "".join(chunks).upper()


def parse_fasta_header(header):
    tokens = header.split()
    values = {"nr_isoform_id": tokens[0] if tokens else ""}
    for token in tokens[1:]:
        if "=" in token:
            key, value = token.split("=", 1)
            values[key] = value
    return values


def read_tsv(path):
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8-sig", newline="") as handle:
        yield from csv.DictReader(handle, delimiter="\t")


def write_tsv_gz(path, rows, fields):
    with gzip.open(path, "wt", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t", lineterminator="\n", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def wrap(sequence, width=60):
    for start in range(0, len(sequence), width):
        yield sequence[start:start + width]


def sequence_metrics(sequence):
    sequence = sequence.upper()
    length = len(sequence)
    counts = Counter(sequence)
    canonical = sum(counts[base] for base in "ACGT")
    n_fraction = counts["N"] / length if length else 1.0
    invalid_fraction = (length - canonical - counts["N"]) / length if length else 1.0
    entropy = 0.0
    if canonical:
        for base in "ACGT":
            if counts[base]:
                frequency = counts[base] / canonical
                entropy -= frequency * math.log2(frequency)
    longest_run = 0
    previous = None
    run = 0
    for base in sequence:
        if base == previous:
            run += 1
        else:
            previous, run = base, 1
        longest_run = max(longest_run, run)
    return {
        "n_fraction": n_fraction,
        "invalid_base_fraction": invalid_fraction,
        "base_entropy": entropy,
        "longest_homopolymer": longest_run,
    }


def candidate_qc(row, median_length, peer_count, args):
    metrics = sequence_metrics(row["sequence"])
    reasons = []
    length = row["sequence_length"]
    if length < args.min_sequence_length:
        reasons.append("TOO_SHORT")
    if length > args.max_sequence_length:
        reasons.append("EXTREME_LENGTH")
    if metrics["n_fraction"] > args.max_n_fraction:
        reasons.append("HIGH_N_FRACTION")
    if metrics["invalid_base_fraction"] > 0:
        reasons.append("INVALID_BASES")
    if metrics["base_entropy"] < args.min_base_entropy:
        reasons.append("LOW_COMPLEXITY")
    if peer_count >= 2 and median_length:
        ratio = length / median_length
        if ratio < 1 / args.max_length_fold or ratio > args.max_length_fold:
            reasons.append("PEER_LENGTH_OUTLIER")
    return metrics, reasons


def parse_feature_breakpoints(row):
    parts = clean(row.get("breakpoint_id")).split("|")
    if len(parts) >= 5:
        return normalise_breakpoint(parts[-2]), normalise_breakpoint(parts[-1])
    parts = clean(row.get("feature_id")).split("|")
    if len(parts) >= 5:
        return normalise_breakpoint(parts[3]), normalise_breakpoint(parts[4])
    return "", ""


def signature(fusion, splice):
    return clean(fusion), clean(splice)


def metadata_candidates(core, sample):
    names = [
        f"{sample}.fusion_isoforms.nr_metadata.tsv",
        "fusion_isoforms.nr_metadata.tsv",
        f"{sample}.fusion_isoforms.nr_metadata.tsv.gz",
        "fusion_isoforms.nr_metadata.tsv.gz",
    ]
    return [core / name for name in names]


def locate_fasta(sequence_root, sample, template):
    expected = sequence_root / template.format(sample=sample)
    if expected.is_file():
        return expected
    core = sequence_root / sample / "core"
    alternatives = [
        core / f"{sample}.fusion_isoforms.nr.fa",
        core / "fusion_isoforms.nr.fa",
        core / f"{sample}.fusion_isoforms.nr.fa.gz",
        core / "fusion_isoforms.nr.fa.gz",
    ]
    return next((path for path in alternatives if path.is_file()), expected)


def load_metadata(core, sample):
    path = next((p for p in metadata_candidates(core, sample) if p.is_file()), None)
    if path is None:
        return {}, None
    return {clean(row.get("nr_isoform_id")): row for row in read_tsv(path)}, path


def candidate_row(sample, fasta_path, header, sequence, metadata):
    parsed = parse_fasta_header(header)
    nr_id = parsed.get("nr_isoform_id", "")
    meta = metadata.get(nr_id, {})
    fusion = clean(meta.get("fusion_name")) or clean(parsed.get("fusion"))
    left_bp = clean(meta.get("left_breakpoint")) or clean(parsed.get("left_breakpoint"))
    right_bp = clean(meta.get("right_breakpoint")) or clean(parsed.get("right_breakpoint"))
    splice = clean(meta.get("splice_type")) or clean(parsed.get("splice_type"))
    support = integer(meta.get("support_read_count") or parsed.get("support"))
    return {
        "sample_id": sample,
        "nr_isoform_id": nr_id,
        "fusion_name": fusion,
        "left_breakpoint": normalise_breakpoint(left_bp),
        "right_breakpoint": normalise_breakpoint(right_bp),
        "splice_type": splice,
        "internal_junction_chain": normalise_chain(meta.get("internal_junction_chain")),
        "nr_support_reads": support,
        "representative_read_id": clean(meta.get("representative_read_id")) or clean(parsed.get("representative_read")),
        "sequence": sequence,
        "sequence_length": len(sequence),
        "sequence_sha256": hashlib.sha256(sequence.encode("ascii")).hexdigest() if sequence else "",
        "source_fasta": str(fasta_path),
        "has_metadata": bool(meta),
    }


def choose_match(call, candidates, junction_tolerance):
    if not candidates:
        return None, "no_signature_match", 0
    chain = normalise_chain(call.get("internal_junction_chain"))
    if chain:
        exact_chain = [candidate for candidate in candidates if candidate["internal_junction_chain"] == chain]
        if len(exact_chain) == 1:
            return exact_chain[0], "exact_junction_chain", 1
        if len(exact_chain) > 1:
            candidates = exact_chain
        elif not exact_chain:
            fuzzy_chain = [candidate for candidate in candidates if junction_chain_close(candidate["internal_junction_chain"], chain, junction_tolerance)]
            if len(fuzzy_chain) == 1:
                return fuzzy_chain[0], "fuzzy_junction_chain", 1
            if len(fuzzy_chain) > 1:
                candidates = fuzzy_chain
    support = integer(call.get("sample_support_reads"))
    same_support = [candidate for candidate in candidates if candidate["nr_support_reads"] == support]
    if len(same_support) == 1:
        return same_support[0], "unique_support_read_count", 1
    if len(candidates) == 1:
        return candidates[0], "unique_breakpoint_splice_signature", 1
    return None, "ambiguous_candidates", len(candidates)


def parse_args():
    base = Path(__file__).resolve().parent.parent
    project = base.parent
    parser = argparse.ArgumentParser(description="Aggregate HC fusion isoform sequences from per-sample NR FASTA files.")
    parser.add_argument(
        "--hc-isoform-calls", type=Path,
        default=base / "result" / "01.cancer_only_calls" / "01_cancer_only_high_confidence_isoform_sample_calls.tsv.gz",
        help="Cancer-only Step-01 high-confidence isoform sample-call table.",
    )
    parser.add_argument(
        "--sequence-root", type=Path, default=project / "data" / "metadata",
        help="Root containing SAMPLE/core/SAMPLE.fusion_isoforms.nr.fa.",
    )
    parser.add_argument(
        "--fasta-template", default="{sample}/core/{sample}.fusion_isoforms.nr.fa",
        help="Path template relative to --sequence-root; {sample} is replaced with sample_id.",
    )
    parser.add_argument("--breakpoint-tolerance", type=int, default=5, help="Per-side breakpoint matching tolerance in bp. Default: 5.")
    parser.add_argument("--junction-tolerance", type=int, default=5, help="Per-coordinate internal-junction matching tolerance in bp. Default: 5.")
    parser.add_argument("--min-sequence-length", type=int, default=200, help="Minimum length for the high-quality FASTA. Default: 200.")
    parser.add_argument("--max-sequence-length", type=int, default=100000, help="Maximum length for the high-quality FASTA. Default: 100000.")
    parser.add_argument("--max-n-fraction", type=float, default=0.01, help="Maximum N fraction for the high-quality FASTA. Default: 0.01.")
    parser.add_argument("--min-base-entropy", type=float, default=1.0, help="Minimum A/C/G/T Shannon entropy. Default: 1.0 bits.")
    parser.add_argument("--max-length-fold", type=float, default=3.0, help="Maximum fold deviation from the median peer length when >=2 samples support an isoform. Default: 3.")
    parser.add_argument("--output-dir", type=Path, default=base / "result" / "05.isoform_sequences")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if any HC call is unmatched or ambiguous.")
    return parser.parse_args()


def main():
    args = parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    calls = list(read_tsv(args.hc_isoform_calls))
    calls_by_sample = defaultdict(list)
    for row in calls:
        calls_by_sample[clean(row.get("sample_id"))].append(row)

    mappings, audits = [], []
    matched_by_feature = defaultdict(list)
    sample_stats = []
    for sample in sorted(calls_by_sample):
        sample_calls = calls_by_sample[sample]
        fasta_path = locate_fasta(args.sequence_root, sample, args.fasta_template)
        if not fasta_path.is_file():
            for call in sample_calls:
                audits.append({"sample_id": sample, "feature_id": call.get("feature_id", ""), "fusion_name": call.get("fusion_name", ""), "status": "missing_fasta", "candidate_count": 0, "source_fasta": str(fasta_path)})
            sample_stats.append({"sample_id": sample, "hc_call_count": len(sample_calls), "fasta_record_count": 0, "matched_call_count": 0, "status": "missing_fasta", "fasta_path": str(fasta_path), "metadata_path": ""})
            continue

        metadata, metadata_path = load_metadata(fasta_path.parent, sample)
        relevant_fusions = {clean(row.get("fusion_name")) for row in sample_calls}
        index = defaultdict(list)
        fasta_record_count = 0
        for header, sequence in fasta_iter(fasta_path):
            fasta_record_count += 1
            candidate = candidate_row(sample, fasta_path, header, sequence, metadata)
            if candidate["fusion_name"] not in relevant_fusions:
                continue
            index[signature(candidate["fusion_name"], candidate["splice_type"])].append(candidate)

        matched_n = 0
        for call in sample_calls:
            left_bp, right_bp = parse_feature_breakpoints(call)
            candidates = [
                candidate for candidate in index.get(signature(call.get("fusion_name"), call.get("splice_type")), [])
                if breakpoint_close(left_bp, candidate["left_breakpoint"], args.breakpoint_tolerance)
                and breakpoint_close(right_bp, candidate["right_breakpoint"], args.breakpoint_tolerance)
            ]
            match, method, candidate_count = choose_match(call, candidates, args.junction_tolerance)
            if match is None:
                audits.append({"sample_id": sample, "feature_id": call.get("feature_id", ""), "fusion_name": call.get("fusion_name", ""), "status": method, "candidate_count": candidate_count, "source_fasta": str(fasta_path)})
                continue
            matched_n += 1
            row = {
                "feature_id": clean(call.get("feature_id")),
                "sample_id": sample,
                "cell_line": clean(call.get("cell_line")),
                "cancer": clean(call.get("cancer")),
                "fusion_name": clean(call.get("fusion_name")),
                "breakpoint_id": clean(call.get("breakpoint_id")),
                "splice_type": clean(call.get("splice_type")),
                "internal_junction_chain": normalise_chain(call.get("internal_junction_chain")),
                "sample_support_reads": integer(call.get("sample_support_reads")),
                "nr_isoform_id": match["nr_isoform_id"],
                "nr_support_reads": match["nr_support_reads"],
                "representative_read_id": match["representative_read_id"],
                "sequence_length": match["sequence_length"],
                "sequence_sha256": match["sequence_sha256"],
                "match_method": method,
                "source_fasta": match["source_fasta"],
                "sequence": match["sequence"],
            }
            mappings.append(row)
            matched_by_feature[row["feature_id"]].append(row)
        sample_stats.append({"sample_id": sample, "hc_call_count": len(sample_calls), "fasta_record_count": fasta_record_count, "matched_call_count": matched_n, "status": "complete" if matched_n == len(sample_calls) else "partial", "fasta_path": str(fasta_path), "metadata_path": str(metadata_path or "")})

    representatives, candidate_qc_rows, rejected_features = [], [], []
    for feature_id, rows in matched_by_feature.items():
        median_length = statistics.median(row["sequence_length"] for row in rows)
        passed = []
        for row in rows:
            metrics, reasons = candidate_qc(row, median_length, len(rows), args)
            qc = dict(row, **metrics, peer_sequence_count=len(rows), peer_median_length=median_length, sequence_qc_status="PASS" if not reasons else ";".join(reasons))
            candidate_qc_rows.append(qc)
            if not reasons:
                passed.append(qc)
        if not passed:
            rejected_features.append({
                "feature_id": feature_id,
                "fusion_name": rows[0]["fusion_name"],
                "candidate_count": len(rows),
                "rejection_reasons": ";".join(sorted({reason for row in candidate_qc_rows[-len(rows):] for reason in row["sequence_qc_status"].split(";")})),
            })
            continue
        method_score = {"exact_junction_chain": 4, "fuzzy_junction_chain": 3, "unique_support_read_count": 2, "unique_breakpoint_splice_signature": 1}
        chosen = max(
            passed,
            key=lambda row: (
                method_score.get(row["match_method"], 0),
                row["sample_support_reads"],
                row["nr_support_reads"],
                -abs(math.log(max(row["sequence_length"], 1) / median_length)),
                -row["n_fraction"],
                row["sequence_length"],
                row["sample_id"],
                row["nr_isoform_id"],
            ),
        )
        representatives.append(dict(chosen, supporting_sequence_count=len(rows), passing_sequence_count=len(passed), supporting_sequence_samples=";".join(sorted({row["sample_id"] for row in rows}))))
    representatives.sort(key=lambda row: (row["fusion_name"], row["feature_id"]))

    fasta_out = args.output_dir / "05_high_quality_isoform_sequences.fa.gz"
    with gzip.open(fasta_out, "wt", encoding="utf-8", newline="") as handle:
        for number, row in enumerate(representatives, 1):
            atlas_id = f"PCFRIA_ISO{number:07d}"
            row["atlas_sequence_id"] = atlas_id
            header = (
                f">{atlas_id} fusion={row['fusion_name']} feature_id={row['feature_id']} "
                f"length={row['sequence_length']} representative_sample={row['sample_id']} "
                f"representative_nr_isoform={row['nr_isoform_id']} supporting_samples={len(row['supporting_sequence_samples'].split(';'))} "
                f"sha256={row['sequence_sha256']}"
            )
            handle.write(header + "\n")
            for line in wrap(row["sequence"]):
                handle.write(line + "\n")

    mapping_fields = ["feature_id", "sample_id", "cell_line", "cancer", "fusion_name", "breakpoint_id", "splice_type", "internal_junction_chain", "sample_support_reads", "nr_isoform_id", "nr_support_reads", "representative_read_id", "sequence_length", "sequence_sha256", "match_method", "source_fasta"]
    representative_fields = ["atlas_sequence_id", "feature_id", "fusion_name", "breakpoint_id", "splice_type", "internal_junction_chain", "sequence_length", "sequence_qc_status", "sequence_sha256", "n_fraction", "invalid_base_fraction", "base_entropy", "longest_homopolymer", "peer_sequence_count", "peer_median_length", "sample_id", "cell_line", "cancer", "nr_isoform_id", "representative_read_id", "sample_support_reads", "nr_support_reads", "match_method", "supporting_sequence_count", "passing_sequence_count", "supporting_sequence_samples", "source_fasta"]
    candidate_qc_fields = ["feature_id", "sample_id", "cell_line", "cancer", "fusion_name", "nr_isoform_id", "sequence_length", "sequence_qc_status", "n_fraction", "invalid_base_fraction", "base_entropy", "longest_homopolymer", "peer_sequence_count", "peer_median_length", "sample_support_reads", "nr_support_reads", "match_method", "sequence_sha256", "source_fasta"]
    rejected_fields = ["feature_id", "fusion_name", "candidate_count", "rejection_reasons"]
    audit_fields = ["sample_id", "feature_id", "fusion_name", "status", "candidate_count", "source_fasta"]
    sample_fields = ["sample_id", "hc_call_count", "fasta_record_count", "matched_call_count", "status", "fasta_path", "metadata_path"]
    write_tsv_gz(args.output_dir / "05_isoform_sample_sequence_mapping.tsv.gz", mappings, mapping_fields)
    write_tsv_gz(args.output_dir / "05_high_quality_isoform_sequence_catalog.tsv.gz", representatives, representative_fields)
    write_tsv_gz(args.output_dir / "05_isoform_sequence_candidate_qc.tsv.gz", candidate_qc_rows, candidate_qc_fields)
    write_tsv_gz(args.output_dir / "05_isoforms_without_high_quality_sequence.tsv.gz", rejected_features, rejected_fields)
    write_tsv_gz(args.output_dir / "05_isoform_sequence_unresolved.tsv.gz", audits, audit_fields)
    write_tsv_gz(args.output_dir / "05_isoform_sequence_sample_audit.tsv.gz", sample_stats, sample_fields)

    reasons = Counter(row["status"] for row in audits)
    summary = {
        "hc_isoform_sample_calls": len(calls),
        "hc_unique_isoforms": len({clean(row.get('feature_id')) for row in calls}),
        "samples_expected": len(calls_by_sample),
        "samples_with_fasta": sum(row["status"] != "missing_fasta" for row in sample_stats),
        "matched_sample_calls": len(mappings),
        "unresolved_sample_calls": len(audits),
        "unresolved_reasons": dict(sorted(reasons.items())),
        "unique_isoforms_with_high_quality_sequence": len(representatives),
        "unique_isoforms_without_high_quality_sequence": len(rejected_features),
        "passing_candidate_sequences": sum(row["sequence_qc_status"] == "PASS" for row in candidate_qc_rows),
        "rejected_candidate_sequences": sum(row["sequence_qc_status"] != "PASS" for row in candidate_qc_rows),
        "candidate_qc_reasons": dict(sorted(Counter(reason for row in candidate_qc_rows if row["sequence_qc_status"] != "PASS" for reason in row["sequence_qc_status"].split(";")).items())),
        "sequence_qc_thresholds": {"min_length_nt": args.min_sequence_length, "max_length_nt": args.max_sequence_length, "max_n_fraction": args.max_n_fraction, "min_base_entropy_bits": args.min_base_entropy, "max_peer_length_fold": args.max_length_fold},
        "representative_rule": "QC pass; exact/fuzzy junction-chain match; sample support; NR support; closeness to peer median length; N fraction; length; stable IDs",
        "breakpoint_tolerance_bp": args.breakpoint_tolerance,
        "junction_tolerance_bp": args.junction_tolerance,
        "sequence_root": str(args.sequence_root),
        "hc_isoform_calls": str(args.hc_isoform_calls),
        "representative_fasta": str(fasta_out),
    }
    (args.output_dir / "05_isoform_sequence_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    if args.strict and audits:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
