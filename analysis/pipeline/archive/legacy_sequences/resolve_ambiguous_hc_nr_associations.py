#!/usr/bin/env python3
"""Conservatively resolve ambiguous HC-isoform to CTAT NR-sequence links.

The primary builder deliberately rejects HC calls that match more than one row
in ``fusion_isoforms.nr_metadata.tsv``.  This audit/rescue utility resolves only
cases supported by one of two independent, reproducible signals:

1. exactly one candidate has the same normalized internal-junction chain; or
2. exactly one candidate is sequence-concordant with NR sequences that were
   uniquely linked to the same standardized HC ``feature_id`` in other samples.

Supporting-read count is reported but is never used to choose a candidate.
Unresolved cases remain unresolved rather than being forced to a sequence.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import importlib.util
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path


def clean(value) -> str:
    return "" if value is None else str(value).strip()


def open_text(path: Path, mode: str = "rt"):
    if str(path).endswith(".gz"):
        return gzip.open(path, mode, encoding="utf-8", newline="")
    return path.open(mode.replace("t", ""), encoding="utf-8", newline="")


def load_builder(path: Path):
    spec = importlib.util.spec_from_file_location("fusion_sequence_builder", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to import builder: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def normalize_chain(value: str) -> str:
    """Normalize harmless spelling differences without discarding coordinates."""
    text = clean(value).upper()
    text = text.replace("CHR", "")
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"(?<=\d),(?=\d)", "", text)
    text = text.replace("=>", ">").replace("->", ">")
    text = re.sub(r"[;|]+", ";", text).strip(";")
    return text


def nr_id(row: dict) -> str:
    for key in (
        "nr_isoform_id", "fusion_isoform_id", "isoform_id", "transcript_id",
        "contig_id", "sequence_id", "accession", "id",
    ):
        if clean(row.get(key)):
            value = clean(row[key]).split()[0]
            return value.split("|", 1)[0] if value.startswith("CTATLRF_") else value
    return ""


def breakpoint_candidates(builder, hc: dict, rows: list[dict], tolerance: int) -> list[dict]:
    fusion = clean(hc.get("fusion_name"))
    splice = clean(hc.get("splice_type"))
    result = []
    for row in rows:
        if clean(row.get("fusion_name")) != fusion:
            continue
        if clean(row.get("splice_type")) != splice:
            continue
        if not builder.breakpoint_close(row.get("left_breakpoint", ""),
                                        hc.get("left_breakpoint", ""), tolerance):
            continue
        if not builder.breakpoint_close(row.get("right_breakpoint", ""),
                                        hc.get("right_breakpoint", ""), tolerance):
            continue
        result.append(row)
    return result


def kmers(sequence: str, k: int) -> set[str]:
    sequence = re.sub(r"[^ACGT]", "", sequence.upper())
    if len(sequence) < k:
        return {sequence} if sequence else set()
    return {sequence[i:i + k] for i in range(len(sequence) - k + 1)}


def sequence_score(candidate: str, anchors: list[str], k: int) -> float:
    """Maximum symmetric k-mer overlap with a trusted same-feature anchor."""
    ck = kmers(candidate, k)
    if not ck:
        return 0.0
    best = 0.0
    for anchor in anchors:
        ak = kmers(anchor, k)
        if not ak:
            continue
        shared = len(ck & ak)
        # F1-like overlap penalizes both unexplained candidate and anchor bases.
        score = (2.0 * shared) / (len(ck) + len(ak))
        best = max(best, score)
    return best


def read_sample_list(path: Path | None) -> set[str]:
    if path is None:
        return set()
    with open_text(path) as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    return {clean(r.get("sample_id") or next(iter(r.values()), "")) for r in rows}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--builder-script", type=Path, required=True)
    parser.add_argument("--metadata-root", type=Path, required=True)
    parser.add_argument("--hc-isoform-calls", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--sample-list", type=Path)
    parser.add_argument("--breakpoint-tolerance", type=int, default=5)
    parser.add_argument("--kmer-size", type=int, default=15)
    parser.add_argument("--min-anchor-score", type=float, default=0.80)
    parser.add_argument("--min-score-margin", type=float, default=0.10)
    args = parser.parse_args()

    for path in (args.builder_script, args.metadata_root, args.hc_isoform_calls):
        if not path.exists():
            raise SystemExit(f"Not found: {path}")
    if args.sample_list and not args.sample_list.exists():
        raise SystemExit(f"Not found: {args.sample_list}")
    args.output_dir.mkdir(parents=True, exist_ok=True)

    builder = load_builder(args.builder_script)
    selected = read_sample_list(args.sample_list)
    hc_by_sample = builder.load_hc(args.hc_isoform_calls, selected)

    sample_data = {}
    anchors: dict[str, list[str]] = defaultdict(list)
    primary_counts = Counter()

    # Pass 1: reproduce primary associations and collect trusted same-feature
    # sequences to serve as cross-sample anchors.
    for sample, hc_rows in hc_by_sample.items():
        core = args.metadata_root / sample / "core"
        metadata = builder.find_one(core, [
            f"{sample}.fusion_isoforms.nr_metadata.tsv",
            "*fusion_isoforms.nr_metadata.tsv",
        ])
        fasta = builder.find_one(core, [
            f"{sample}.fusion_isoforms.nr.fa", "*fusion_isoforms.nr.fa",
        ])
        if not metadata or not fasta:
            primary_counts["MISSING_NR_INPUT"] += len(hc_rows)
            continue
        with open_text(metadata) as handle:
            nr_rows = list(csv.DictReader(handle, delimiter="\t"))
        sequences = builder.read_fasta(fasta)
        sample_data[sample] = (nr_rows, sequences)
        for hc in hc_rows:
            match, rule = builder.match_hc(hc, nr_rows, args.breakpoint_tolerance)
            primary_counts[rule] += 1
            if match is None:
                continue
            nid = nr_id(match)
            if nid and nid in sequences and clean(hc.get("feature_id")):
                anchors[clean(hc["feature_id"])].append(sequences[nid])

    audit = []
    resolved = []
    rescue_counts = Counter()

    # Pass 2: revisit only primary ambiguous associations.
    for sample, hc_rows in hc_by_sample.items():
        if sample not in sample_data:
            continue
        nr_rows, sequences = sample_data[sample]
        for hc in hc_rows:
            primary_match, primary_rule = builder.match_hc(
                hc, nr_rows, args.breakpoint_tolerance
            )
            if primary_match is not None or primary_rule != "NO_UNIQUE_NR_MATCH":
                continue

            candidates = breakpoint_candidates(
                builder, hc, nr_rows, args.breakpoint_tolerance
            )
            feature_id = clean(hc.get("feature_id"))
            hc_chain = normalize_chain(hc.get("internal_junction_chain", ""))
            normalized_matches = [
                row for row in candidates
                if hc_chain and normalize_chain(row.get("internal_junction_chain", "")) == hc_chain
            ]

            selected_row = None
            rescue_rule = "UNRESOLVED"
            scores = []
            if len(normalized_matches) == 1:
                selected_row = normalized_matches[0]
                rescue_rule = "UNIQUE_NORMALIZED_JUNCTION_CHAIN"
            elif anchors.get(feature_id):
                for row in candidates:
                    nid = nr_id(row)
                    seq = sequences.get(nid, "")
                    scores.append((sequence_score(seq, anchors[feature_id], args.kmer_size), nid, row))
                scores.sort(key=lambda item: (item[0], item[1]), reverse=True)
                if scores:
                    best = scores[0][0]
                    second = scores[1][0] if len(scores) > 1 else 0.0
                    if best >= args.min_anchor_score and best - second >= args.min_score_margin:
                        selected_row = scores[0][2]
                        rescue_rule = "UNIQUE_SAME_FEATURE_SEQUENCE_ANCHOR"

            chosen_id = nr_id(selected_row) if selected_row else ""
            top_score = scores[0][0] if scores else ""
            second_score = scores[1][0] if len(scores) > 1 else ""
            status = "RESOLVED" if selected_row else "UNRESOLVED"
            rescue_counts[rescue_rule] += 1
            record = {
                "sample_id": sample,
                "feature_id": feature_id,
                "fusion_name": clean(hc.get("fusion_name")),
                "left_breakpoint": clean(hc.get("left_breakpoint")),
                "right_breakpoint": clean(hc.get("right_breakpoint")),
                "splice_type": clean(hc.get("splice_type")),
                "internal_junction_chain": clean(hc.get("internal_junction_chain")),
                "candidate_count": len(candidates),
                "normalized_chain_match_count": len(normalized_matches),
                "same_feature_anchor_count": len(anchors.get(feature_id, [])),
                "status": status,
                "rescue_rule": rescue_rule,
                "resolved_nr_isoform_id": chosen_id,
                "top_anchor_score": f"{top_score:.6f}" if top_score != "" else "",
                "second_anchor_score": f"{second_score:.6f}" if second_score != "" else "",
                "score_margin": f"{top_score - second_score:.6f}" if top_score != "" and second_score != "" else "",
                "candidate_nr_isoform_ids": ",".join(nr_id(row) for row in candidates),
            }
            audit.append(record)
            if selected_row:
                resolved.append(record)

    fields = list(audit[0]) if audit else [
        "sample_id", "feature_id", "status", "rescue_rule", "resolved_nr_isoform_id"
    ]
    audit_path = args.output_dir / "ambiguous_hc_nr_secondary_association_audit.tsv.gz"
    with gzip.open(audit_path, "wt", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader(); writer.writerows(audit)

    resolved_path = args.output_dir / "resolved_hc_nr_associations.tsv"
    with resolved_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader(); writer.writerows(resolved)

    summary = {
        "primary_association_counts": dict(primary_counts),
        "ambiguous_records_reaudited": len(audit),
        "resolved": len(resolved),
        "unresolved": len(audit) - len(resolved),
        "rescue_rules": dict(rescue_counts),
        "parameters": {
            "breakpoint_tolerance": args.breakpoint_tolerance,
            "kmer_size": args.kmer_size,
            "min_anchor_score": args.min_anchor_score,
            "min_score_margin": args.min_score_margin,
        },
        "important_note": "Unresolved records are intentionally not forced to an NR sequence.",
    }
    summary_path = args.output_dir / "ambiguous_hc_nr_secondary_association_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
