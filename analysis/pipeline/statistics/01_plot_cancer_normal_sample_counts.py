#!/usr/bin/env python3
"""Plot current cancer and normal sample counts by cancer context."""
from __future__ import annotations

import argparse
import csv
import re
from collections import Counter
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np


ORDER = [
    "B-ALL", "BRCA", "CESC", "COAD", "ESCC", "KIRC", "LAML", "LCML",
    "LIHC", "LUAD", "LUSC", "NB", "OV", "PAAD", "PRAD", "SKCM", "STAD",
]


def clean(value):
    return str(value or "").strip()


def read_tsv(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def contexts(value):
    return [x.strip() for x in re.split(r"[;；]", clean(value)) if x.strip()]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cancer-metadata", type=Path, required=True)
    parser.add_argument("--normal-tags", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()

    cancer_rows = read_tsv(args.cancer_metadata)
    normal_rows = read_csv(args.normal_tags)
    cancer_ids = {clean(row.get("sample_id")) for row in cancer_rows if clean(row.get("sample_id"))}
    normal_ids = {clean(row.get("sample_id")) for row in normal_rows if clean(row.get("sample_id"))}
    if len(cancer_ids) != len(cancer_rows) or len(normal_ids) != len(normal_rows):
        raise SystemExit("Duplicate or missing sample_id detected")

    cancer_counts = Counter(clean(row.get("cancer")) for row in cancer_rows)
    normal_counts = Counter(context for row in normal_rows for context in contexts(row.get("cancer")))
    unknown = sorted((set(cancer_counts) | set(normal_counts)) - set(ORDER) - {""})
    if unknown:
        raise SystemExit(f"Unexpected cancer context(s): {', '.join(unknown)}")

    args.output_dir.mkdir(parents=True, exist_ok=True)
    summary_path = args.output_dir / "cancer_normal_sample_counts.tsv"
    with summary_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["cancer_context", "cancer_samples", "normal_samples"],
                                delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows({"cancer_context": name, "cancer_samples": cancer_counts[name],
                          "normal_samples": normal_counts[name]} for name in ORDER)

    cancer = np.array([cancer_counts[x] for x in ORDER])
    normal = np.array([normal_counts[x] for x in ORDER])
    y = np.arange(len(ORDER))
    height = 0.36
    fig, ax = plt.subplots(figsize=(10.5, 8.2))
    fig.patch.set_facecolor("white")
    ax.set_facecolor("white")
    cancer_bars = ax.barh(y - height / 2, cancer, height, color="#E76F51",
                          label=f"Cancer cell-line samples (n={len(cancer_ids)})")
    normal_bars = ax.barh(y + height / 2, normal, height, color="#2A9D8F",
                          label=f"Normal samples (n={len(normal_ids)} unique)")
    ax.set_yticks(y, ORDER)
    ax.invert_yaxis()
    ax.set_xlabel("Number of samples")
    ax.set_title("Cancer and normal long-read sample coverage", loc="left",
                 fontsize=16, fontweight="bold", pad=18)
    ax.text(0, 1.015,
            "Normal samples mapped to multiple cancer contexts are counted in each applicable group.",
            transform=ax.transAxes, fontsize=9, color="#52606D")
    ax.xaxis.grid(True, color="#D9E2E8", linewidth=0.8)
    ax.set_axisbelow(True)
    ax.spines[["top", "right", "left"]].set_visible(False)
    ax.spines["bottom"].set_color("#9AAAB5")
    ax.tick_params(axis="y", length=0)
    ax.legend(frameon=False, loc="lower right")
    ax.bar_label(cancer_bars, labels=[str(x) if x else "" for x in cancer],
                 padding=3, fontsize=8, color="#8F3F2B")
    ax.bar_label(normal_bars, labels=[str(x) if x else "0" for x in normal],
                 padding=3, fontsize=8, color="#176C63")
    ax.set_xlim(0, max(cancer.max(), normal.max()) * 1.14)
    fig.text(0.99, 0.012,
             "Cancer: authoritative database inventory; Normal: current normal-sample tag manifest",
             ha="right", fontsize=8, color="#6B7C87")
    fig.tight_layout(rect=(0, 0.035, 1, 1))

    png = args.output_dir / "cancer_normal_sample_counts.png"
    svg = args.output_dir / "cancer_normal_sample_counts.svg"
    fig.savefig(png, dpi=300, bbox_inches="tight")
    fig.savefig(svg, bbox_inches="tight")
    plt.close(fig)
    print(f"Cancer samples: {len(cancer_ids)}; normal samples: {len(normal_ids)}")
    print(f"Created: {png}")
    print(f"Created: {svg}")
    print(f"Created: {summary_path}")


if __name__ == "__main__":
    main()
