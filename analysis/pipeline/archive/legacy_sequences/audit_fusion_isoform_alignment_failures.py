#!/usr/bin/env python3
"""Classify fusion-partner transcriptome alignment failures from an existing PAF.

No alignment is rerun.  The program reconstructs the Q00000001... mapping using
the same HC-to-NR logic as build_fusion_isoform_sequences.py, then assigns each
left/right partner to PASS_ALIGNMENT, SHORT_ALIGNMENT, LOW_IDENTITY,
NO_ALIGNMENT, or REFERENCE_GENE_MISSING.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path


def load_builder(path: Path):
    spec = importlib.util.spec_from_file_location("fusion_sequence_builder", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot import {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--builder-script", type=Path, required=True)
    parser.add_argument("--metadata-root", type=Path, required=True)
    parser.add_argument("--hc-isoform-calls", type=Path, required=True)
    parser.add_argument("--sample-list", type=Path)
    parser.add_argument("--annotation-gtf", type=Path, required=True)
    parser.add_argument("--paf", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--min-side-bases", type=int, default=80)
    parser.add_argument("--min-identity", type=float, default=0.85)
    args = parser.parse_args()
    for path in (args.builder_script, args.metadata_root, args.hc_isoform_calls,
                 args.annotation_gtf, args.paf):
        if not path.exists():
            parser.error(f"Not found: {path}")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    b = load_builder(args.builder_script)

    selected = set()
    if args.sample_list:
        with b.open_text(args.sample_list) as handle:
            selected = {b.clean(row.get("sample_id")) for row in csv.DictReader(handle, delimiter="\t")}
    hc_by_sample = b.load_hc(args.hc_isoform_calls, selected)
    wanted = {b.strip_version(row.get(key, "")) for rows in hc_by_sample.values() for row in rows
              for key in ("left_gene", "right_gene") if b.clean(row.get(key))}
    txs, alias_to_tx, gene_to_tx = b.load_annotation(args.annotation_gtf, wanted)

    # Reproduce query numbering exactly as the builder did.
    query_info = {}
    qnumber = 0
    association_failures = []
    for sample, hc_rows in hc_by_sample.items():
        core = args.metadata_root / sample / "core"
        metadata = b.find_one(core, [f"{sample}.fusion_isoforms.nr_metadata.tsv", "*fusion_isoforms.nr_metadata.tsv"])
        nr_fasta = b.find_one(core, [f"{sample}.fusion_isoforms.nr.fa", "*fusion_isoforms.nr.fa"])
        if not metadata or not nr_fasta:
            continue
        with b.open_text(metadata) as handle:
            nr_rows = list(csv.DictReader(handle, delimiter="\t"))
        sequences = b.read_fasta(nr_fasta)
        for hc in hc_rows:
            nr, rule = b.match_hc(hc, nr_rows)
            if nr is None:
                association_failures.append({"sample_id": sample, "feature_id": hc.get("feature_id", ""),
                                             "reason": rule})
                continue
            nrid = b.clean(nr.get("nr_isoform_id"))
            if nrid not in sequences:
                association_failures.append({"sample_id": sample, "feature_id": hc.get("feature_id", ""),
                                             "nr_isoform_id": nrid, "reason": "NR_SEQUENCE_NOT_FOUND"})
                continue
            qnumber += 1
            qid = f"Q{qnumber:08d}"
            query_info[qid] = {
                "query_id": qid, "sample_id": sample, "feature_id": hc.get("feature_id", ""),
                "nr_isoform_id": nrid, "fusion_name": hc.get("fusion_name", ""),
                "left_gene": b.strip_version(hc.get("left_gene", "")),
                "right_gene": b.strip_version(hc.get("right_gene", "")),
            }

    # Retain every raw PAF hit for an annotated fusion-partner transcript.  Do
    # not apply the builder's 80-bp/85%-identity filters here.
    hits = {}
    with args.paf.open(encoding="utf-8") as handle:
        for raw in handle:
            fields = raw.rstrip("\n").split("\t")
            if len(fields) < 12 or fields[0] not in query_info:
                continue
            tid = b.resolve_target(fields[5], alias_to_tx)
            if not tid or tid not in txs:
                continue
            aligned = int(fields[10]); matches = int(fields[9])
            identity = matches / aligned if aligned else 0.0
            hits.setdefault(fields[0], []).append({
                "transcript_id": tid, "aligned_bases": aligned,
                "matches": matches, "identity": identity, "mapq": int(fields[11]),
            })

    rows = []
    for qid, info in query_info.items():
        for side, gene in (("left", info["left_gene"]), ("right", info["right_gene"])):
            allowed = gene_to_tx.get(gene, set())
            partner_hits = [hit for hit in hits.get(qid, []) if hit["transcript_id"] in allowed]
            if not allowed:
                status = "REFERENCE_GENE_MISSING"
                best = None
            elif not partner_hits:
                status = "NO_ALIGNMENT"
                best = None
            else:
                # Prefer qualified hits, then longer alignments, identity and
                # MAPQ.  Classification considers all hits for this partner.
                qualified = [x for x in partner_hits if x["aligned_bases"] >= args.min_side_bases
                             and x["identity"] >= args.min_identity]
                if qualified:
                    status = "PASS_ALIGNMENT"
                    pool = qualified
                elif max(x["aligned_bases"] for x in partner_hits) < args.min_side_bases:
                    status = "SHORT_ALIGNMENT"
                    pool = partner_hits
                else:
                    status = "LOW_IDENTITY"
                    pool = [x for x in partner_hits if x["aligned_bases"] >= args.min_side_bases]
                best = max(pool, key=lambda x: (x["aligned_bases"], x["identity"], x["mapq"]))
            rows.append({**info, "side": side, "gene": gene, "classification": status,
                         "reference_transcript_count": len(allowed), "raw_partner_hit_count": len(partner_hits),
                         "best_transcript_id": best["transcript_id"] if best else "",
                         "best_aligned_bases": best["aligned_bases"] if best else "",
                         "best_identity": f"{best['identity']:.6f}" if best else "",
                         "best_mapq": best["mapq"] if best else ""})

    fields = ["query_id", "sample_id", "feature_id", "nr_isoform_id", "fusion_name",
              "left_gene", "right_gene", "side", "gene",
              "classification", "reference_transcript_count", "raw_partner_hit_count", "best_transcript_id",
              "best_aligned_bases", "best_identity", "best_mapq"]
    output = args.output_dir / "fusion_isoform_partner_alignment_audit.tsv.gz"
    with gzip.open(output, "wt", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader(); writer.writerows(rows)

    by_side = {}
    for side in ("left", "right"):
        by_side[side] = dict(Counter(row["classification"] for row in rows if row["side"] == side))
    per_query = Counter()
    grouped = {}
    for row in rows:
        grouped.setdefault(row["query_id"], {})[row["side"]] = row["classification"]
    for pair in grouped.values():
        left, right = pair.get("left", ""), pair.get("right", "")
        if left == right == "PASS_ALIGNMENT":
            per_query["BOTH_PASS"] += 1
        elif "SHORT_ALIGNMENT" in {left, right}:
            per_query["AT_LEAST_ONE_SHORT_ALIGNMENT"] += 1
        elif "LOW_IDENTITY" in {left, right}:
            per_query["AT_LEAST_ONE_LOW_IDENTITY"] += 1
        elif "REFERENCE_GENE_MISSING" in {left, right}:
            per_query["AT_LEAST_ONE_REFERENCE_GENE_MISSING"] += 1
        elif "NO_ALIGNMENT" in {left, right}:
            per_query["AT_LEAST_ONE_NO_ALIGNMENT"] += 1
        else:
            per_query["OTHER"] += 1
    summary = {
        "queries": len(query_info), "partner_records": len(rows),
        "thresholds": {"min_side_bases": args.min_side_bases, "min_identity": args.min_identity},
        "by_side": by_side, "per_query_priority_classification": dict(per_query),
        "association_failures_before_alignment": dict(Counter(x["reason"] for x in association_failures)),
        "important_note": "NO_ALIGNMENT means no partner-specific hit was emitted in the existing PAF; it can include minimap2 chain/secondary-hit suppression.",
    }
    (args.output_dir / "fusion_isoform_partner_alignment_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
