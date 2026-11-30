#!/usr/bin/env python3
"""Review failed sample-level fusion RNA reconstruction using retained evidence.

This is a rescue *candidate* audit. It never promotes a failed call to a
sequence-bearing isoform; candidates require re-projection and validation.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
from collections import Counter, defaultdict
from pathlib import Path


def read_tsv(path: Path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as handle:
        yield from csv.DictReader(handle, delimiter="\t")


def write_tsv(path: Path, rows: list[dict], fields: list[str]):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def nr_matches(hc: dict, nr_rows: list[dict]):
    """Reproduce the exact/core/fuzzy matching tiers of the reconstruction."""
    keys = ("fusion_name", "left_breakpoint", "right_breakpoint", "splice_type", "internal_junction_chain")
    exact = [r for r in nr_rows if all((r.get(k) or "").strip() == (hc.get(k) or "").strip() for k in keys)]
    if exact:
        return "EXACT", exact
    core = keys[:-1]
    core_matches = [r for r in nr_rows if all((r.get(k) or "").strip() == (hc.get(k) or "").strip() for k in core)]
    if core_matches:
        return "CORE", core_matches
    # Fuzzy matches must be reviewed against breakpoint coordinates; the
    # original reconstruction allows at most 5 bp on each side.
    def parse_bp(value):
        parts = (value or "").rsplit(":", 2)
        return (parts[0], int(parts[1]), parts[2]) if len(parts) == 3 else None
    def close(a, b):
        try:
            aa, bb = parse_bp(a), parse_bp(b)
            return aa[0] == bb[0] and aa[2] == bb[2] and abs(aa[1] - bb[1]) <= 5
        except (ValueError, TypeError, IndexError):
            return False
    fuzzy = [r for r in nr_rows if r.get("fusion_name") == hc.get("fusion_name")
             and r.get("splice_type") == hc.get("splice_type")
             and close(r.get("left_breakpoint"), hc.get("left_breakpoint"))
             and close(r.get("right_breakpoint"), hc.get("right_breakpoint"))]
    return "FUZZY", fuzzy


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--metadata-root", type=Path, required=True)
    parser.add_argument("--hc-isoform-calls", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    audit = args.run_dir / "06_reference_projected_isoform_audit.tsv.gz"
    if not audit.is_file():
        parser.error(f"Missing reconstruction audit: {audit}")
    failed = [r for r in read_tsv(audit) if r.get("status") == "FAILED"]
    hc_by_key = {(r["sample_id"], r["feature_id"]): r for r in read_tsv(args.hc_isoform_calls)}
    by_sample = defaultdict(list)
    for row in failed:
        by_sample[row["sample_id"]].append(row)
    results, chains = [], []
    for sample, sample_rows in sorted(by_sample.items()):
        checkpoint = args.run_dir / "checkpoints" / sample / "read_audit.tsv.gz"
        read_by_nr = defaultdict(list)
        if checkpoint.is_file():
            for row in read_tsv(checkpoint):
                read_by_nr[row["nr_isoform_id"]].append(row)
        core = args.metadata_root / sample / "core"
        nr_file = core / f"{sample}.fusion_isoforms.nr_metadata.tsv"
        if not nr_file.is_file():
            nr_file = core / "fusion_isoforms.nr_metadata.tsv"
        nr_rows = list(read_tsv(nr_file)) if nr_file.is_file() else []
        for row in sample_rows:
            reason, nrid = row.get("reason", ""), row.get("nr_isoform_id", "")
            relevant = read_by_nr.get(nrid, [])
            reject = Counter(r.get("reason") or "PASS" for r in relevant)
            clean = [r for r in relevant if r.get("status") == "PASS" and r.get("chain_signature")]
            chain_counts = Counter(r["chain_signature"] for r in clean)
            match_kind, matches = "", []
            if reason == "NO_UNIQUE_NR_MATCH":
                hc = hc_by_key.get((sample, row["feature_id"]))
                if hc:
                    hc = dict(hc)
                    if not hc.get("left_breakpoint") or not hc.get("right_breakpoint"):
                        parts = (hc.get("breakpoint_id") or hc.get("event_id") or "").split("|")
                        if len(parts) >= 5:
                            hc["left_breakpoint"], hc["right_breakpoint"] = parts[3:5]
                    match_kind, matches = nr_matches(hc, nr_rows)
            if reason == "NO_DOMINANT_GENOMIC_EXON_CHAIN":
                for signature, count in chain_counts.most_common():
                    chains.append({"sample_id": sample, "feature_id": row["feature_id"],
                                   "nr_isoform_id": nrid, "chain_signature": signature,
                                   "exact_chain_reads": count, "raw_ids": ";".join(
                                       r["raw_id"] for r in clean if r["chain_signature"] == signature)})
                action = "RECLUSTER_CHAINS" if len(chain_counts) > 1 and max(chain_counts.values(), default=0) >= 2 else "INSUFFICIENT_REPRODUCIBLE_CHAIN"
            elif reason == "NO_CLEAN_SINGLE_JUNCTION_READ":
                action = "REVIEW_RAW_ALIGNMENTS" if relevant else "NO_READ_AUDIT_AVAILABLE"
            elif reason == "NO_UNIQUE_NR_MATCH":
                action = "REVIEW_NR_MEMBERSHIP" if matches else "NO_MATCHING_NR_CANDIDATE"
            else:
                action = "REVIEW_OTHER_FAILURE"
            results.append({"sample_id": sample, "feature_id": row["feature_id"],
                            "fusion_name": row.get("fusion_name", ""), "failure_reason": reason,
                            "review_action": action, "nr_isoform_id": nrid,
                            "reads_audited": len(relevant), "read_rejection_counts": ";".join(
                                f"{key}:{count}" for key, count in reject.most_common()),
                            "clean_chain_count": len(chain_counts), "largest_exact_chain_reads": max(chain_counts.values(), default=0),
                            "nr_match_tier": match_kind, "nr_candidate_count": len(matches),
                            "nr_candidate_ids": ";".join(r.get("nr_isoform_id", "") for r in matches)})
    args.output_dir.mkdir(parents=True, exist_ok=True)
    write_tsv(args.output_dir / "failed_call_rescue_review.tsv", results,
              ["sample_id", "feature_id", "fusion_name", "failure_reason", "review_action",
               "nr_isoform_id", "reads_audited", "read_rejection_counts", "clean_chain_count",
               "largest_exact_chain_reads", "nr_match_tier", "nr_candidate_count", "nr_candidate_ids"])
    write_tsv(args.output_dir / "candidate_exon_chains.tsv", chains,
              ["sample_id", "feature_id", "nr_isoform_id", "chain_signature", "exact_chain_reads", "raw_ids"])
    summary = {"failed_calls": len(results), "failure_reasons": dict(Counter(r["failure_reason"] for r in results)),
               "review_actions": dict(Counter(r["review_action"] for r in results)),
               "candidate_exact_chains": len(chains),
               "interpretation": "Review candidates only; no failed call is promoted to a sequence."}
    (args.output_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
