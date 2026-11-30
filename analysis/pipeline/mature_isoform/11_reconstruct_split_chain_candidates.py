#!/usr/bin/env python3
"""Reconstruct candidate RNA sequences from independently supported split chains.

Uses the original clean-read audit and retained genomic SAM. Results are
provisional and do not modify the published reconstruction or database.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import importlib.util
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path


def legacy_module():
    path = Path(__file__).resolve().parents[1] / "archive" / "legacy_sequences" / "06.build_reference_projected_fusion_sequences.py"
    spec = importlib.util.spec_from_file_location("fusion_projection_for_split_rescue", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclass resolves its module at import time
    spec.loader.exec_module(module)
    return module


def rows(path):
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", newline="") as handle:
        yield from csv.DictReader(handle, delimiter="\t")


def write_tsv(path, data, fields):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(data)


def reconstruct_read(core, alignments, audit, left_bp, right_bp):
    raw_id = audit["raw_id"]
    alns = alignments.get(raw_id, [])
    left = core.candidate_alignments(alns, left_bp, "left", 100, 20, 50)
    right = core.candidate_alignments(alns, right_bp, "right", 100, 20, 50)
    if not left or not right or core.ambiguous(left, .95) or core.ambiguous(right, .95):
        raise ValueError("ALIGNMENT_NOT_UNIQUE_OR_ANCHOR_MISSING")
    la, ra = left[0], right[0]
    if core.orientation_state(la, left_bp[2]) != core.orientation_state(ra, right_bp[2]):
        raise ValueError("ORIENTATION_CONFLICT")
    if min(la.identity, ra.identity) < .85:
        raise ValueError("LOW_IDENTITY")
    chosen = {(a.record.rname, a.record.pos1, a.record.cigar, a.record.flag) for a in (la, ra)}
    extra = [a for a in alns if a.record.mapq >= 20 and a.query_aligned >= 50
             and (a.record.rname, a.record.pos1, a.record.cigar, a.record.flag) not in chosen]
    if any(a.score >= min(la.score, ra.score) * .90 for a in extra):
        raise ValueError("COMPETING_ALIGNMENT")
    lm, rm = core.anchor_metrics(la, left_bp, "left"), core.anchor_metrics(ra, right_bp, "right")
    if str(lm[2]) != audit.get("left_observed_anchor") or str(rm[2]) != audit.get("right_observed_anchor"):
        raise ValueError("AUDIT_ANCHOR_CHANGED")
    effective_left = (left_bp[0], lm[2] if audit.get("left_anchor_method") == "EXTENDED_BLOCK_BOUNDARY_RESCUE" else left_bp[1], left_bp[2])
    effective_right = (right_bp[0], rm[2] if audit.get("right_anchor_method") == "EXTENDED_BLOCK_BOUNDARY_RESCUE" else right_bp[1], right_bp[2])
    lb, rb = core.trim_blocks(la, effective_left, "left"), core.trim_blocks(ra, effective_right, "right")
    if not lb or not rb or core.chain_signature(lb, rb, effective_left, effective_right) != audit["chain_signature"]:
        raise ValueError("EXON_CHAIN_CHANGED")
    return {"raw_id": raw_id, "left": lb, "right": rb,
            "left_bp": effective_left, "right_bp": effective_right,
            "identity": (la.identity + ra.identity) / 2,
            "aligned": la.query_aligned + ra.query_aligned}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run-dir", type=Path, required=True)
    p.add_argument("--review-dir", type=Path, required=True)
    p.add_argument("--reference-fasta", type=Path, required=True)
    p.add_argument("--output-dir", type=Path, required=True)
    p.add_argument("--min-chain-reads", type=int, default=3)
    args = p.parse_args()
    if args.min_chain_reads < 3:
        p.error("A split-chain candidate requires at least three independent reads")
    core = legacy_module()
    audit_path = args.run_dir / "06_reference_projected_isoform_audit.tsv.gz"
    review_path = args.review_dir / "failed_call_rescue_review.tsv"
    chain_path = args.review_dir / "candidate_exon_chains.tsv"
    for path in (audit_path, review_path, chain_path, args.reference_fasta):
        if not path.is_file():
            p.error(f"Missing input: {path}")
    failed = {(r["sample_id"], r["feature_id"]): r for r in rows(audit_path)
              if r.get("reason") == "NO_DOMINANT_GENOMIC_EXON_CHAIN" and r.get("status") == "FAILED"}
    review = {(r["sample_id"], r["feature_id"]): r for r in rows(review_path)
              if r["review_action"] == "RECLUSTER_CHAINS"}
    targets = defaultdict(list)
    for row in rows(chain_path):
        key = (row["sample_id"], row["feature_id"])
        if key in review and key in failed and int(row["exact_chain_reads"]) >= args.min_chain_reads:
            targets[row["sample_id"]].append(row)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    ref = core.FastaIndex(args.reference_fasta)
    results, fasta = [], []
    try:
        for sample, candidates in sorted(targets.items()):
            checkpoint = args.run_dir / "checkpoints" / sample
            sam = checkpoint / f"{sample}.fusion_reads.hg38.sam"
            read_audit = checkpoint / "read_audit.tsv.gz"
            if not sam.is_file() or not read_audit.is_file():
                raise FileNotFoundError(f"Retained SAM/read audit required for {sample}: {sam}")
            alignments = core.read_sam(sam)
            read_by_nr = defaultdict(list)
            for r in rows(read_audit):
                read_by_nr[r["nr_isoform_id"]].append(r)
            for candidate in candidates:
                key = (sample, candidate["feature_id"])
                call = failed[key]
                signature = candidate["chain_signature"]
                original = [r for r in read_by_nr[candidate["nr_isoform_id"]]
                            if r.get("status") == "PASS" and r.get("chain_signature") == signature]
                declared = set(candidate["raw_ids"].split(";"))
                cid = "split_" + hashlib.sha256("\0".join((sample, key[1], signature)).encode()).hexdigest()[:20]
                record = {"candidate_id": cid, "sample_id": sample, "feature_id": key[1],
                          "fusion_name": call["fusion_name"], "nr_isoform_id": candidate["nr_isoform_id"],
                          "exon_chain_signature": signature, "original_clean_reads": len(original),
                          "validated_reads": 0, "sequence_length": "", "junction_offset": "",
                          "left_blocks": "", "right_blocks": "", "status": "REJECT", "reason": ""}
                if {r["raw_id"] for r in original} != declared or len(original) != int(candidate["exact_chain_reads"]):
                    record["reason"] = "READ_MEMBERSHIP_CHANGED"
                    results.append(record)
                    continue
                lbp, rbp = core.parse_breakpoint(call["left_breakpoint"]), core.parse_breakpoint(call["right_breakpoint"])
                validated, errors = [], Counter()
                for r in original:
                    try:
                        validated.append(reconstruct_read(core, alignments, r, lbp, rbp))
                    except ValueError as exc:
                        errors[str(exc)] += 1
                record["validated_reads"] = len(validated)
                if len(validated) < args.min_chain_reads:
                    record["reason"] = "INSUFFICIENT_REVALIDATED_READS:" + ";".join(f"{k}={v}" for k,v in errors.items())
                    results.append(record)
                    continue
                def boundaries(r):
                    return (min(x[0] for x in r["left"]), max(x[1] for x in r["left"]),
                            min(x[0] for x in r["right"]), max(x[1] for x in r["right"]))
                med = [statistics.median(boundaries(r)[i] for r in validated) for i in range(4)]
                chosen = min(validated, key=lambda r: (sum(abs(a-b) for a,b in zip(boundaries(r), med)),
                                                       -r["identity"], -r["aligned"], r["raw_id"]))
                left_seq = core.projected_sequence(ref, lbp[0], chosen["left"], lbp[2])
                right_seq = core.projected_sequence(ref, rbp[0], chosen["right"], rbp[2])
                if not left_seq or not right_seq:
                    record["reason"] = "REFERENCE_EXTRACTION_FAILED"
                    results.append(record)
                    continue
                sequence = left_seq + right_seq
                record.update({"sequence_length": len(sequence), "junction_offset": len(left_seq),
                               "left_blocks": core.serialize_blocks(lbp[0], chosen["left"], lbp[2]),
                               "right_blocks": core.serialize_blocks(rbp[0], chosen["right"], rbp[2]),
                               "status": "CANDIDATE", "reason": "SPLIT_CHAIN_REPROJECTED"})
                fasta.append((cid, sequence))
                results.append(record)
            del alignments
    finally:
        ref.close()
    write_tsv(args.output_dir / "split_chain_candidates.tsv", results,
              ["candidate_id", "sample_id", "feature_id", "fusion_name", "nr_isoform_id",
               "exon_chain_signature", "original_clean_reads", "validated_reads", "sequence_length",
               "junction_offset", "left_blocks", "right_blocks", "status", "reason"])
    with (args.output_dir / "split_chain_candidates.fa").open("w", encoding="utf-8") as handle:
        for cid, seq in fasta:
            handle.write(f">{cid}\n")
            for i in range(0, len(seq), 80):
                handle.write(seq[i:i+80] + "\n")
    summary = {"reviewed_calls": len({(r["sample_id"], r["feature_id"]) for r in results}),
               "reviewed_chains": len(results), "reconstructed_candidate_chains": len(fasta),
               "result_statuses": dict(Counter(r["status"] for r in results)),
               "publication_status": "PROVISIONAL; validate split isoform identity before database import"}
    (args.output_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
