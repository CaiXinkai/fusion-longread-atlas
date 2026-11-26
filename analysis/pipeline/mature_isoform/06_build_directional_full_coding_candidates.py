#!/usr/bin/env python3
"""Rebuild terminal-audited fusion candidates with directional SAM logic.

Unlike the exploratory script 05, this implementation deliberately reuses the
same alignment parsing, orientation checks, anchor selection, transcript-order
trimming, and reference projection used by the cohort reconstruction.  This is
needed for intrachromosomal fusions such as EML4--ALK: a coordinate-wide trim
can accidentally include blocks on the wrong side of a supplementary alignment.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import importlib.util
import statistics
import sys
from collections import defaultdict
from pathlib import Path


def open_text(path: Path):
    return gzip.open(path, "rt", encoding="utf-8", newline="") if str(path).endswith(".gz") else path.open(encoding="utf-8", newline="")


def legacy_module():
    path = Path(__file__).parents[1] / "archive" / "legacy_sequences" / "06.build_reference_projected_fusion_sequences.py"
    spec = importlib.util.spec_from_file_location("reference_projection_core", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load reconstruction core: {path}")
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolves postponed annotations via sys.modules while the
    # legacy reconstruction module is executing.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def integer(value: str, fallback: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


def select_alignment(core, alignments, breakpoint, side, observed_anchor: int):
    """Use the previous read-audit anchor to select the same directional hit."""
    candidates = core.candidate_alignments(
        alignments, breakpoint, side, anchor_tolerance=250,
        min_mapq=0, min_side_bases=1,
    )
    if not candidates:
        return None
    return min(candidates, key=lambda aln: (
        abs(core.anchor_metrics(aln, breakpoint, side)[2] - observed_anchor),
        core.anchor_distance(aln, breakpoint, side),
        -aln.score, -aln.record.mapq, -aln.identity, -aln.query_aligned,
    ))


def boundaries(item):
    left, right = item["left_blocks"], item["right_blocks"]
    return (
        min(start for start, _ in left), max(end for _, end in left),
        min(start for start, _ in right), max(end for _, end in right),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--terminal-audit", type=Path, required=True)
    parser.add_argument("--reference-fasta", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--fusion", default="EML4--ALK")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    core = legacy_module()

    direct = defaultdict(set)
    with open_text(args.terminal_audit) as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            if row.get("coding_terminal_status") == "DIRECT_FULL_CODING_CANDIDATE":
                direct[(row["sample_id"], row["nr_isoform_id"])].add(row["raw_id"])

    reference = core.FastaIndex(args.reference_fasta)
    candidates = defaultdict(list)
    skipped = []
    try:
        for (sample, nr_id), raw_ids in sorted(direct.items()):
            checkpoint = args.run_dir / "checkpoints" / sample
            isoform_path = checkpoint / "isoform_audit.tsv.gz"
            reads_path = checkpoint / "read_audit.tsv.gz"
            sam_path = checkpoint / f"{sample}.fusion_reads.hg38.sam"
            isoforms = {
                (row.get("nr_isoform_id"), row.get("fusion_name")): row
                for row in csv.DictReader(open_text(isoform_path), delimiter="\t")
            }
            isoform = isoforms.get((nr_id, args.fusion))
            if not isoform:
                continue
            left_bp = core.parse_breakpoint(isoform["left_breakpoint"])
            right_bp = core.parse_breakpoint(isoform["right_breakpoint"])
            audits = {
                (row.get("nr_isoform_id"), row.get("raw_id")): row
                for row in csv.DictReader(open_text(reads_path), delimiter="\t")
            }
            sam = core.read_sam(sam_path)
            for raw_id in sorted(raw_ids):
                audit = audits.get((nr_id, raw_id))
                if not audit or audit.get("status") != "PASS":
                    skipped.append((sample, nr_id, raw_id, "MISSING_PASS_AUDIT"))
                    continue
                effective_left = (left_bp[0], integer(audit.get("left_observed_anchor"), left_bp[1]), left_bp[2])
                effective_right = (right_bp[0], integer(audit.get("right_observed_anchor"), right_bp[1]), right_bp[2])
                alignments = sam.get(raw_id, [])
                left = select_alignment(core, alignments, left_bp, "left", effective_left[1])
                right = select_alignment(core, alignments, right_bp, "right", effective_right[1])
                if not left or not right:
                    skipped.append((sample, nr_id, raw_id, "DIRECTIONAL_ALIGNMENT_NOT_FOUND"))
                    continue
                # The original audit requires a coherent transcript orientation.
                if core.orientation_state(left, left_bp[2]) != core.orientation_state(right, right_bp[2]):
                    skipped.append((sample, nr_id, raw_id, "INCOHERENT_TRANSCRIPT_ORIENTATION"))
                    continue
                left_blocks = core.trim_blocks(left, effective_left, "left")
                right_blocks = core.trim_blocks(right, effective_right, "right")
                if not left_blocks or not right_blocks:
                    skipped.append((sample, nr_id, raw_id, "EMPTY_DIRECTIONAL_BLOCKS"))
                    continue
                chain = audit.get("chain_signature") or "UNSPECIFIED_CHAIN"
                candidates[(isoform["feature_id"], chain)].append({
                    "sample": sample, "nr": nr_id, "raw": raw_id, "isoform": isoform,
                    "audit": audit, "left_blocks": left_blocks, "right_blocks": right_blocks,
                    "identity": float(audit.get("alignment_identity") or 0),
                    "aligned": left.query_aligned + right.query_aligned,
                    "effective_left": effective_left, "effective_right": effective_right,
                })

        table = args.output_dir / "eml4_alk_directional_full_coding_candidates.tsv"
        fasta = args.output_dir / "eml4_alk_directional_full_coding_candidates.fa"
        evidence = args.output_dir / "eml4_alk_directional_candidate_read_support.tsv"
        skipped_path = args.output_dir / "eml4_alk_directional_rebuild_skipped.tsv"
        fields = ["candidate_id", "fusion_name", "feature_id", "genomic_chain_signature", "supporting_direct_full_reads", "samples", "representative_sample", "representative_nr_isoform", "representative_raw_id", "sequence_length", "junction_offset", "sequence_class", "reconstruction_method"]
        evidence_fields = ["candidate_id", "sample_id", "nr_isoform_id", "raw_id", "feature_id", "genomic_chain_signature"]
        with table.open("w", encoding="utf-8", newline="") as tab, fasta.open("w", encoding="utf-8") as fa, evidence.open("w", encoding="utf-8", newline="") as ev:
            writer = csv.DictWriter(tab, fieldnames=fields, delimiter="\t", lineterminator="\n")
            evidence_writer = csv.DictWriter(ev, fieldnames=evidence_fields, delimiter="\t", lineterminator="\n")
            writer.writeheader(); evidence_writer.writeheader()
            for index, ((feature, chain), members) in enumerate(sorted(candidates.items()), 1):
                med = [int(round(statistics.median([boundaries(member)[i] for member in members]))) for i in range(4)]
                chosen = min(members, key=lambda item: (
                    sum(abs(a - b) for a, b in zip(boundaries(item), med)),
                    -item["identity"], -item["aligned"], item["raw"],
                ))
                isoform = chosen["isoform"]
                left_seq = core.projected_sequence(reference, chosen["effective_left"][0], chosen["left_blocks"], chosen["effective_left"][2])
                right_seq = core.projected_sequence(reference, chosen["effective_right"][0], chosen["right_blocks"], chosen["effective_right"][2])
                sequence = left_seq + right_seq
                candidate_id = f"EML4_ALK_DIRECTIONAL_FULLCODING_{index:03d}"
                row = {
                    "candidate_id": candidate_id, "fusion_name": args.fusion,
                    "feature_id": feature, "genomic_chain_signature": chain,
                    "supporting_direct_full_reads": len(members),
                    "samples": ";".join(sorted({member["sample"] for member in members})),
                    "representative_sample": chosen["sample"], "representative_nr_isoform": chosen["nr"],
                    "representative_raw_id": chosen["raw"], "sequence_length": len(sequence),
                    "junction_offset": len(left_seq),
                    "sequence_class": "OBSERVED_FULL_CODING_SPAN_REFERENCE_PROJECTED",
                    "reconstruction_method": "DIRECTIONAL_AUDIT_ANCHOR_TRIM",
                }
                writer.writerow(row)
                for member in members:
                    evidence_writer.writerow({"candidate_id": candidate_id, "sample_id": member["sample"], "nr_isoform_id": member["nr"], "raw_id": member["raw"], "feature_id": feature, "genomic_chain_signature": chain})
                fa.write(">" + "|".join(f"{key}={value}" for key, value in row.items() if key not in {"genomic_chain_signature", "samples"}) + "\n")
                for offset in range(0, len(sequence), 80):
                    fa.write(sequence[offset:offset + 80] + "\n")
        with skipped_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
            writer.writerow(["sample_id", "nr_isoform_id", "raw_id", "reason"])
            writer.writerows(skipped)
        print({"direct_terminal_reads": sum(len(x) for x in direct.values()), "reconstructed_reads": sum(len(x) for x in candidates.values()), "candidate_sequences": len(candidates), "skipped": len(skipped), "fasta": str(fasta), "table": str(table)})
    finally:
        reference.close()


if __name__ == "__main__":
    main()
