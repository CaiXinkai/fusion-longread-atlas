#!/usr/bin/env python3
"""Analyse sequence preferences around high-confidence fusion breakpoints.

Usage
-----
python 06.analyze_breakpoint_sequence_preferences.py \
    PROJECT_ROOT OUTPUT_DIR HG38_FASTA [FLANK_BP]

The FASTA must have a samtools-compatible ``.fai`` index.  Breakpoints are
deduplicated by standardized breakpoint feature_id before sequence summaries
are calculated, preventing recurrent features from being over-weighted.

Coordinate convention
---------------------
The standardized CTAT-LR-Fusion coordinates are treated as 1-based genomic
breakpoint bases.  Sequence windows are reverse-complemented for minus-strand
partners so all reported contexts are in gene/transcript orientation.  The
putative donor motif is bases +1/+2 after the left breakpoint and the putative
acceptor motif is bases -2/-1 before the right breakpoint.  These motifs are
therefore descriptive and should be validated against exon annotation before
being described as functional splice sites.
"""

from __future__ import annotations

import csv
import gzip
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path


LEVEL_ORDER = ["Cancer-only", "Cancer-Normal", "Normal-only"]
BASES = "ACGT"
BASE_COLORS = {"A": "#009E73", "C": "#0072B2", "G": "#E69F00", "T": "#D55E00"}
GROUP_COLORS = {
    "Cancer-only": "#E64B35",
    "Cancer-Normal": "#8E6C8A",
    "Normal-only": "#3C5488",
}
BP_RE = re.compile(r"^(?P<chrom>[^:]+):(?P<pos>\d+):(?P<strand>[+-])$")


def die(message: str) -> None:
    raise SystemExit(message)


def revcomp(seq: str) -> str:
    return seq.translate(str.maketrans("ACGTNacgtn", "TGCANtgcan"))[::-1].upper()


def open_text(path: Path):
    return gzip.open(path, "rt", encoding="utf-8-sig", newline="") if path.suffix == ".gz" else path.open("r", encoding="utf-8-sig", newline="")


class IndexedFasta:
    """Minimal dependency-free reader for samtools-indexed FASTA files."""

    def __init__(self, fasta: Path):
        self.fasta = fasta
        self.fai = Path(str(fasta) + ".fai")
        if not self.fai.exists():
            die(f"Missing FASTA index: {self.fai}\nCreate it with: samtools faidx \"{fasta}\"")
        self.index = {}
        with self.fai.open("r", encoding="utf-8") as handle:
            for line in handle:
                fields = line.rstrip("\n").split("\t")
                if len(fields) >= 5:
                    self.index[fields[0]] = tuple(map(int, fields[1:5]))
        self.handle = fasta.open("rb")

    def resolve_chrom(self, chrom: str) -> str | None:
        if chrom in self.index:
            return chrom
        alt = chrom[3:] if chrom.startswith("chr") else "chr" + chrom
        return alt if alt in self.index else None

    def fetch(self, chrom: str, start0: int, end0: int) -> str | None:
        chrom = self.resolve_chrom(chrom)
        if chrom is None:
            return None
        length, offset, line_bases, line_width = self.index[chrom]
        if start0 < 0 or end0 > length or start0 >= end0:
            return None
        byte_start = offset + (start0 // line_bases) * line_width + (start0 % line_bases)
        self.handle.seek(byte_start)
        needed = end0 - start0
        chunks = []
        obtained = 0
        while obtained < needed:
            line = self.handle.readline()
            if not line:
                return None
            clean = line.strip().decode("ascii")
            take = min(needed - obtained, len(clean))
            chunks.append(clean[:take])
            obtained += take
        return "".join(chunks).upper()

    def oriented_window(self, chrom: str, pos1: int, strand: str, flank: int) -> str | None:
        # pos1 is the central 1-based genomic base; fetch interval is inclusive.
        seq = self.fetch(chrom, pos1 - flank - 1, pos1 + flank)
        if seq is None or len(seq) != 2 * flank + 1:
            return None
        return revcomp(seq) if strand == "-" else seq

    def close(self) -> None:
        self.handle.close()


def parse_breakpoint_id(feature_id: str):
    parsed = []
    for token in feature_id.split("|"):
        match = BP_RE.match(token)
        if match:
            parsed.append((match.group("chrom"), int(match.group("pos")), match.group("strand")))
    return parsed[0:2] if len(parsed) >= 2 else None


def parse_breakpoint_token(value: str):
    match = BP_RE.match((value or "").strip())
    if not match:
        return None
    return match.group("chrom"), int(match.group("pos")), match.group("strand")


def gc_fraction(seq: str) -> float:
    valid = [b for b in seq if b in BASES]
    return (sum(b in "GC" for b in valid) / len(valid)) if valid else math.nan


def microhomology(left: str, right: str, flank: int, maximum: int = 10) -> int:
    left_transcript = left[: flank + 1]
    right_transcript = right[flank:]
    limit = min(maximum, len(left_transcript), len(right_transcript))
    for size in range(limit, 0, -1):
        if left_transcript[-size:] == right_transcript[:size]:
            return size
    return 0


def motif_class(donor: str, acceptor: str) -> str:
    pair = f"{donor}-{acceptor}"
    if pair == "GT-AG":
        return "GT-AG"
    if pair == "GC-AG":
        return "GC-AG"
    if pair == "AT-AC":
        return "AT-AC"
    if "N" in pair or len(donor) != 2 or len(acceptor) != 2:
        return "Unresolved"
    return "Other"


def write_tsv(path: Path, rows, fieldnames) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def save_figure(fig, output_dir: Path, stem: str) -> None:
    for extension in ("png", "pdf", "svg"):
        fig.savefig(output_dir / f"{stem}.{extension}", dpi=400 if extension == "png" else None, bbox_inches="tight")


def configure_matplotlib():
    try:
        import matplotlib.pyplot as plt
        import matplotlib as mpl
    except ImportError:
        die("Missing Python package: matplotlib\nInstall with: python -m pip install matplotlib")
    mpl.rcParams.update({
        "font.family": "Arial",
        "font.size": 8,
        "axes.linewidth": 0.8,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "xtick.major.width": 0.8,
        "ytick.major.width": 0.8,
        "svg.fonttype": "none",
        "pdf.fonttype": 42,
    })
    return plt


def main() -> None:
    if len(sys.argv) < 4:
        die(__doc__)
    project_root = Path(sys.argv[1]).expanduser().resolve()
    output_dir = Path(sys.argv[2]).expanduser().resolve()
    fasta_path = Path(sys.argv[3]).expanduser().resolve()
    flank = int(sys.argv[4]) if len(sys.argv) >= 5 else 20
    if flank < 10:
        die("FLANK_BP must be at least 10")
    output_dir.mkdir(parents=True, exist_ok=True)

    # Use the combined HC table because it retains the exact, observed CTAT
    # breakpoint coordinates. The collapsed breakpoint table contains only the
    # 5-bp-standardised key and must not be used as the centre for sequence
    # extraction.
    calls_path = project_root / "analysis" / "result" / "01.standardized_fusion_keys" / "01_standardized_high_confidence_calls.tsv.gz"
    if not calls_path.exists():
        die(f"Input not found: {calls_path}")
    if not fasta_path.exists():
        die(f"Reference FASTA not found: {fasta_path}")

    feature_rows = {}
    feature_cohorts = defaultdict(set)
    feature_samples = defaultdict(set)
    exact_coordinate_evidence = defaultdict(lambda: defaultdict(lambda: {
        "support": 0, "samples": set(), "isoforms": set(), "row": None
    }))
    seen_exact_evidence = set()
    with open_text(calls_path) as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            fid = row.get("breakpoint_key_primary", "")
            if not fid or str(row.get("isoform_high_confidence", "")).upper() != "TRUE":
                continue
            feature_rows.setdefault(fid, row)
            feature_cohorts[fid].add(row["cohort"])
            feature_samples[fid].add(row["sample_id"])
            left_exact = (row.get("left_breakpoint") or "").strip()
            right_exact = (row.get("right_breakpoint") or "").strip()
            if parse_breakpoint_token(left_exact) is None or parse_breakpoint_token(right_exact) is None:
                continue
            coordinate_key = (left_exact, right_exact)
            evidence = exact_coordinate_evidence[fid][coordinate_key]
            evidence["row"] = row
            evidence["samples"].add(row["sample_id"])
            evidence["isoforms"].add(row.get("isoform_key_primary", ""))
            evidence_key = (fid, coordinate_key, row["sample_id"], row.get("isoform_key_primary", ""))
            if evidence_key not in seen_exact_evidence:
                seen_exact_evidence.add(evidence_key)
                try:
                    evidence["support"] += int(float(row.get("isoform_sample_support_reads") or row.get("support_read_count") or 0))
                except ValueError:
                    pass

    # For each 5-bp-standardised cluster, select an actually observed exact
    # coordinate pair. The most strongly supported exact pair is used;
    # sample/isoform counts and lexical order provide deterministic tie-breaks.
    representative_exact = {}
    for fid, variants in exact_coordinate_evidence.items():
        ranked = sorted(
            variants.items(),
            key=lambda item: (
                -item[1]["support"],
                -len(item[1]["samples"]),
                -len(item[1]["isoforms"]),
                item[0][0], item[0][1],
            ),
        )
        if ranked:
            representative_exact[fid] = ranked[0]

    fasta = IndexedFasta(fasta_path)
    contexts = []
    failed_parse = 0
    failed_reference = 0
    for fid, row in feature_rows.items():
        selected = representative_exact.get(fid)
        if selected is None:
            failed_parse += 1
            continue
        (left_exact, right_exact), exact_evidence = selected
        left_coordinate = parse_breakpoint_token(left_exact)
        right_coordinate = parse_breakpoint_token(right_exact)
        coordinates = [left_coordinate, right_coordinate]
        (lchrom, lpos, lstrand), (rchrom, rpos, rstrand) = coordinates
        left = fasta.oriented_window(lchrom, lpos, lstrand, flank)
        right = fasta.oriented_window(rchrom, rpos, rstrand, flank)
        if left is None or right is None:
            failed_reference += 1
            continue
        cohorts = feature_cohorts[fid]
        group = "Cancer-Normal" if {"Cancer", "Normal"}.issubset(cohorts) else ("Cancer-only" if "Cancer" in cohorts else "Normal-only")
        donor = left[flank + 1: flank + 3]
        acceptor = right[flank - 2: flank]
        contexts.append({
            "feature_id": fid,
            "fusion_name": row.get("fusion_name", ""),
            "left_gene": row.get("left_gene", ""),
            "right_gene": row.get("right_gene", ""),
            "left_breakpoint": f"{lchrom}:{lpos}:{lstrand}",
            "right_breakpoint": f"{rchrom}:{rpos}:{rstrand}",
            "standardized_breakpoint_id": fid,
            "exact_coordinate_pairs_in_standardized_cluster": len(exact_coordinate_evidence[fid]),
            "representative_exact_coordinate_support": exact_evidence["support"],
            "presence_class": group,
            "supporting_sample_n": len(feature_samples[fid]),
            "left_oriented_context": left,
            "right_oriented_context": right,
            "putative_donor_dinucleotide": donor,
            "putative_acceptor_dinucleotide": acceptor,
            "putative_motif_pair": f"{donor}-{acceptor}",
            "motif_class": motif_class(donor, acceptor),
            "microhomology_bp": microhomology(left, right, flank),
            "left_gc_fraction": gc_fraction(left),
            "right_gc_fraction": gc_fraction(right),
            "mean_gc_fraction": (gc_fraction(left) + gc_fraction(right)) / 2,
        })
    fasta.close()

    context_fields = list(contexts[0].keys()) if contexts else ["feature_id"]
    with gzip.open(output_dir / "06_breakpoint_sequence_context.tsv.gz", "wt", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, delimiter="\t", fieldnames=context_fields)
        writer.writeheader()
        writer.writerows(contexts)

    motif_rows = []
    motif_totals = Counter(x["presence_class"] for x in contexts)
    motif_counts = Counter((x["presence_class"], x["motif_class"]) for x in contexts)
    for group in LEVEL_ORDER:
        for motif in ("GT-AG", "GC-AG", "AT-AC", "Other", "Unresolved"):
            count = motif_counts[(group, motif)]
            total = motif_totals[group]
            motif_rows.append({"presence_class": group, "motif_class": motif, "count": count, "total": total, "proportion": count / total if total else math.nan})
    write_tsv(output_dir / "06_motif_class_counts.tsv", motif_rows, ["presence_class", "motif_class", "count", "total", "proportion"])

    frequency_rows = []
    for group in LEVEL_ORDER:
        subset = [x for x in contexts if x["presence_class"] == group]
        for side, key in (("Left", "left_oriented_context"), ("Right", "right_oriented_context")):
            for index, relative_pos in enumerate(range(-flank, flank + 1)):
                counts = Counter(x[key][index] for x in subset)
                denominator = sum(counts[b] for b in BASES)
                for base in BASES:
                    frequency_rows.append({
                        "presence_class": group,
                        "breakpoint_side": side,
                        "relative_position": relative_pos,
                        "base": base,
                        "count": counts[base],
                        "valid_base_total": denominator,
                        "frequency": counts[base] / denominator if denominator else math.nan,
                    })
    write_tsv(output_dir / "06_positional_nucleotide_frequencies.tsv", frequency_rows,
              ["presence_class", "breakpoint_side", "relative_position", "base", "count", "valid_base_total", "frequency"])

    summary_rows = []
    for group in LEVEL_ORDER:
        subset = [x for x in contexts if x["presence_class"] == group]
        mh = sorted(x["microhomology_bp"] for x in subset)
        gc = sorted(x["mean_gc_fraction"] for x in subset if not math.isnan(x["mean_gc_fraction"]))
        def median(values):
            if not values:
                return math.nan
            n = len(values)
            return values[n // 2] if n % 2 else (values[n // 2 - 1] + values[n // 2]) / 2
        summary_rows.append({
            "presence_class": group,
            "unique_breakpoint_n": len(subset),
            "canonical_GT_AG_n": sum(x["motif_class"] == "GT-AG" for x in subset),
            "canonical_GT_AG_fraction": sum(x["motif_class"] == "GT-AG" for x in subset) / len(subset) if subset else math.nan,
            "median_microhomology_bp": median(mh),
            "median_mean_gc_fraction": median(gc),
        })
    write_tsv(output_dir / "06_breakpoint_sequence_summary.tsv", summary_rows,
              ["presence_class", "unique_breakpoint_n", "canonical_GT_AG_n", "canonical_GT_AG_fraction", "median_microhomology_bp", "median_mean_gc_fraction"])

    audit = [
        {"metric": "input_unique_high_confidence_breakpoints", "value": len(feature_rows)},
        {"metric": "sequence_resolved_breakpoints", "value": len(contexts)},
        {"metric": "failed_breakpoint_id_parse", "value": failed_parse},
        {"metric": "failed_reference_lookup_or_edge_window", "value": failed_reference},
        {"metric": "flank_bp_each_side", "value": flank},
        {"metric": "reference_fasta", "value": str(fasta_path)},
        {"metric": "analysis_weighting", "value": "one observation per unique standardized breakpoint"},
        {"metric": "sequence_coordinate_source", "value": "most-supported actually observed exact breakpoint pair within each 5-bp-standardised cluster"},
        {"metric": "rounded_coordinates_used_for_sequence_extraction", "value": "FALSE"},
        {"metric": "motif_coordinate_caveat", "value": "putative motifs; validate with exon annotation"},
    ]
    write_tsv(output_dir / "06_analysis_audit.tsv", audit, ["metric", "value"])

    if not contexts:
        die("No breakpoint sequences could be resolved; inspect 06_analysis_audit.tsv")

    plt = configure_matplotlib()

    # A: positional nucleotide profiles, separated by breakpoint side and cohort presence.
    fig, axes = plt.subplots(2, 3, figsize=(10.0, 5.2), sharex=True, sharey=True)
    lookup = defaultdict(dict)
    for row in frequency_rows:
        lookup[(row["presence_class"], row["breakpoint_side"], row["base"])][row["relative_position"]] = row["frequency"]
    for col, group in enumerate(LEVEL_ORDER):
        for row_index, side in enumerate(("Left", "Right")):
            ax = axes[row_index][col]
            positions = list(range(-flank, flank + 1))
            for base in BASES:
                ax.plot(positions, [lookup[(group, side, base)].get(p, math.nan) for p in positions], color=BASE_COLORS[base], lw=1.2, label=base)
            ax.axvline(0, color="#777777", ls="--", lw=0.7)
            ax.set_title(group if row_index == 0 else "", fontsize=9, weight="bold")
            if col == 0:
                ax.set_ylabel(f"{side} breakpoint\nBase frequency")
            if row_index == 1:
                ax.set_xlabel("Position relative to breakpoint (bp)")
    handles, labels = axes[0][0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=4, frameon=False)
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    save_figure(fig, output_dir, "06A_breakpoint_nucleotide_preferences")
    plt.close(fig)

    # B: putative motif composition.
    fig, ax = plt.subplots(figsize=(5.0, 4.2))
    motif_order = ["GT-AG", "GC-AG", "AT-AC", "Other", "Unresolved"]
    motif_colors = {"GT-AG": "#0072B2", "GC-AG": "#56B4E9", "AT-AC": "#009E73", "Other": "#D55E00", "Unresolved": "#B3B3B3"}
    bottoms = [0.0] * len(LEVEL_ORDER)
    for motif in motif_order:
        values = [next(r["proportion"] for r in motif_rows if r["presence_class"] == g and r["motif_class"] == motif) for g in LEVEL_ORDER]
        ax.bar(LEVEL_ORDER, values, bottom=bottoms, color=motif_colors[motif], width=0.68, label=motif)
        bottoms = [a + b for a, b in zip(bottoms, values)]
    ax.set_ylabel("Proportion of unique breakpoints")
    ax.set_ylim(0, 1)
    ax.legend(frameon=False, bbox_to_anchor=(1.02, 1), loc="upper left")
    ax.tick_params(axis="x", rotation=20)
    fig.tight_layout()
    save_figure(fig, output_dir, "06B_putative_splice_motif_composition")
    plt.close(fig)

    # C: microhomology distribution; points are unique breakpoints.
    fig, ax = plt.subplots(figsize=(5.0, 4.2))
    values = [[x["microhomology_bp"] for x in contexts if x["presence_class"] == g] for g in LEVEL_ORDER]
    violin = ax.violinplot(values, showextrema=False, showmedians=False)
    for body, group in zip(violin["bodies"], LEVEL_ORDER):
        body.set_facecolor(GROUP_COLORS[group]); body.set_edgecolor(GROUP_COLORS[group]); body.set_alpha(0.28)
    box = ax.boxplot(values, widths=0.22, showfliers=False, patch_artist=True)
    for patch, group in zip(box["boxes"], LEVEL_ORDER):
        patch.set_facecolor("white"); patch.set_edgecolor(GROUP_COLORS[group]); patch.set_linewidth(1.0)
    for item in box["whiskers"] + box["caps"]:
        item.set_color("#555555")
    for item in box["medians"]:
        item.set_color("#222222"); item.set_linewidth(1.2)
    ax.set_xticks(range(1, len(LEVEL_ORDER) + 1), LEVEL_ORDER, rotation=20)
    ax.set_ylabel("Breakpoint microhomology (bp)")
    fig.tight_layout()
    save_figure(fig, output_dir, "06C_breakpoint_microhomology")
    plt.close(fig)

    print(f"Completed: {output_dir}")
    print(f"Unique HC breakpoints: {len(feature_rows):,}")
    print(f"Sequence-resolved breakpoints: {len(contexts):,}")


if __name__ == "__main__":
    main()
