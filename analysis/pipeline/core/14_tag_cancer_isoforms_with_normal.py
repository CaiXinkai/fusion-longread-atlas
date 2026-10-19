#!/usr/bin/env python3
"""Tag cancer isoforms using independently clustered normal isoforms.

The cancer feature is the matching anchor. Evidence is reported at three
levels: directed gene pair, representative breakpoint (both sides within the
configured tolerance), and compatible internal junction chain. The final
`normal_detected` flag requires all three plus the same splice type.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import importlib.util
import json
from collections import Counter, defaultdict
from pathlib import Path


def open_text(path: Path, mode="rt"):
    return gzip.open(path, mode, encoding="utf-8", newline="") if path.suffix == ".gz" else path.open(mode.replace("t", ""), encoding="utf-8", newline="")


def load_core(path: Path):
    spec = importlib.util.spec_from_file_location("fusion_core03", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def read_rows(path: Path):
    with open_text(path) as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def bp_compatible(core, cancer, normal, tolerance):
    left_c, right_c = core.parse_breakpoint(cancer.get("left_breakpoint")), core.parse_breakpoint(cancer.get("right_breakpoint"))
    left_n, right_n = core.parse_breakpoint(normal.get("left_breakpoint")), core.parse_breakpoint(normal.get("right_breakpoint"))
    if None in (left_c, right_c, left_n, right_n):
        return False, "", ""
    same_axes = (left_c[0] == left_n[0] and left_c[2] == left_n[2] and
                 right_c[0] == right_n[0] and right_c[2] == right_n[2])
    lo, ro = abs(left_c[1] - left_n[1]), abs(right_c[1] - right_n[1])
    return same_axes and lo <= tolerance and ro <= tolerance, str(lo), str(ro)


def chain_compatible(core, cancer_chain, normal_chain, tolerance):
    match = core.chain_match_to_representative(cancer_chain, normal_chain, tolerance)
    direction = "normal_to_cancer"
    if match is None:
        match = core.chain_match_to_representative(normal_chain, cancer_chain, tolerance)
        direction = "cancer_to_normal"
    if match is None:
        return None
    return direction, match[0], match[1], match[2]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cancer-isoforms", type=Path, required=True)
    parser.add_argument("--normal-isoforms", type=Path, required=True)
    parser.add_argument("--core-script", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--coordinate-tolerance", type=int, default=5)
    args = parser.parse_args()
    core = load_core(args.core_script)
    cancer_rows, normal_rows = read_rows(args.cancer_isoforms), read_rows(args.normal_isoforms)
    args.output_dir.mkdir(parents=True, exist_ok=True)

    normal_by_pair = defaultdict(list)
    for row in normal_rows:
        normal_by_pair[(row.get("left_gene", ""), row.get("right_gene", ""))].append(row)

    evidence_rows, annotated_rows = [], []
    label_counts = Counter()
    added_fields = [
        "normal_detected", "normal_match_level", "normal_gene_pair_detected",
        "normal_breakpoint_detected", "normal_chain_detected", "normal_sample_count",
        "normal_cell_type_count", "normal_samples", "normal_cell_types",
        "normal_cancer_contexts", "normal_total_support_reads", "normal_feature_ids",
    ]
    for cancer in cancer_rows:
        candidates = normal_by_pair.get((cancer.get("left_gene", ""), cancer.get("right_gene", "")), [])
        bp_hits, chain_hits, exact_hits = [], [], []
        for normal in candidates:
            bp_ok, left_offset, right_offset = bp_compatible(core, cancer, normal, args.coordinate_tolerance)
            chain_match = None
            if cancer.get("splice_type") == normal.get("splice_type"):
                chain_match = chain_compatible(core, cancer.get("internal_junction_chain", ""),
                                               normal.get("internal_junction_chain", ""),
                                               args.coordinate_tolerance)
            if bp_ok:
                bp_hits.append(normal)
            if chain_match:
                chain_hits.append(normal)
            if bp_ok and chain_match:
                exact_hits.append(normal)
                evidence_rows.append({
                    "cancer_feature_id": cancer.get("feature_id", ""),
                    "normal_feature_id": normal.get("feature_id", ""),
                    "left_breakpoint_offset_bp": left_offset,
                    "right_breakpoint_offset_bp": right_offset,
                    "chain_match_direction": chain_match[0],
                    "chain_relation": chain_match[1],
                    "chain_max_offset_bp": chain_match[2],
                    "matched_junction_count": chain_match[3],
                    "normal_samples": normal.get("samples", ""),
                    "normal_cell_lines": normal.get("cell_lines", ""),
                    "normal_support_reads": normal.get("total_support_reads", ""),
                })

        selected = exact_hits or bp_hits or chain_hits or candidates
        if exact_hits:
            level = "GENE_PAIR_BREAKPOINT_CHAIN"
        elif bp_hits:
            level = "GENE_PAIR_BREAKPOINT_ONLY"
        elif chain_hits:
            level = "GENE_PAIR_CHAIN_ONLY"
        elif candidates:
            level = "GENE_PAIR_ONLY"
        else:
            level = "NOT_DETECTED"
        samples, cells, contexts, feature_ids = set(), set(), set(), set()
        support = 0
        for row in selected:
            samples.update(x for x in row.get("samples", "").split(",") if x)
            cells.update(x for x in row.get("cell_lines", "").split(",") if x)
            contexts.update(x for x in row.get("cancers", "").split(",") if x)
            feature_ids.add(row.get("feature_id", ""))
            try:
                support += int(row.get("total_support_reads", 0))
            except ValueError:
                pass
        annotated = dict(cancer)
        annotated.update({
            "normal_detected": str(bool(exact_hits)).upper(),
            "normal_match_level": level,
            "normal_gene_pair_detected": str(bool(candidates)).upper(),
            "normal_breakpoint_detected": str(bool(bp_hits)).upper(),
            "normal_chain_detected": str(bool(chain_hits)).upper(),
            "normal_sample_count": len(samples),
            "normal_cell_type_count": len(cells),
            "normal_samples": ",".join(sorted(samples)),
            "normal_cell_types": ",".join(sorted(cells)),
            "normal_cancer_contexts": ",".join(sorted(contexts)),
            "normal_total_support_reads": support,
            "normal_feature_ids": ",".join(sorted(feature_ids)),
        })
        annotated_rows.append(annotated)
        label_counts[level] += 1

    out_table = args.output_dir / "cancer_isoforms.normal_tagged.tsv.gz"
    fields = list(cancer_rows[0]) + [x for x in added_fields if x not in cancer_rows[0]]
    with gzip.open(out_table, "wt", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader(); writer.writerows(annotated_rows)
    evidence_fields = ["cancer_feature_id", "normal_feature_id", "left_breakpoint_offset_bp",
                       "right_breakpoint_offset_bp", "chain_match_direction", "chain_relation",
                       "chain_max_offset_bp", "matched_junction_count", "normal_samples",
                       "normal_cell_lines", "normal_support_reads"]
    with gzip.open(args.output_dir / "cancer_normal_isoform_match_evidence.tsv.gz", "wt", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=evidence_fields, delimiter="\t", lineterminator="\n")
        writer.writeheader(); writer.writerows(evidence_rows)
    summary = {
        "cancer_isoforms": len(cancer_rows), "normal_clustered_isoforms": len(normal_rows),
        "coordinate_tolerance_bp": args.coordinate_tolerance,
        "match_level_counts": dict(label_counts),
        "normal_detected_definition": "directed gene pair + both breakpoints within tolerance + compatible chain + same splice type",
    }
    (args.output_dir / "normal_tagging.summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
