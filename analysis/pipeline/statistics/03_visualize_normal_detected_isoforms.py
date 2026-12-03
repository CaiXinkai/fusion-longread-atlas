#!/usr/bin/env python3
"""Create PPT-ready figures for cancer isoforms detected in normal long-read data."""
from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

import matplotlib as mpl
import matplotlib.pyplot as plt
import numpy as np


ROOT = Path(__file__).resolve().parents[3]
ATLAS = ROOT / "docs" / "data" / "fusion-atlas.json"
DETAILS = ROOT / "docs" / "data" / "details"
OUT = ROOT / "analysis" / "result" / "figures" / "normal_detected_isoforms_ppt"

BLUE = "#0072B2"
ORANGE = "#E69F00"
GREEN = "#009E73"
SKY = "#56B4E9"
RED = "#D55E00"
PURPLE = "#CC79A7"
GREY = "#6B7280"
LIGHT = "#E5E7EB"
INK = "#172033"


def set_style() -> None:
    mpl.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["Microsoft YaHei", "Arial", "DejaVu Sans"],
        "font.size": 15,
        "axes.titlesize": 24,
        "axes.titleweight": "bold",
        "axes.labelsize": 17,
        "axes.edgecolor": "#AAB2C0",
        "axes.linewidth": 0.8,
        "xtick.labelsize": 13,
        "ytick.labelsize": 13,
        "text.color": INK,
        "axes.labelcolor": INK,
        "xtick.color": INK,
        "ytick.color": INK,
        "pdf.fonttype": 42,
        "svg.fonttype": "none",
        "savefig.facecolor": "white",
        "figure.facecolor": "white",
    })


def load_rows() -> tuple[dict, list[dict]]:
    atlas = json.loads(ATLAS.read_text(encoding="utf-8"))
    rows = []
    for path in sorted(DETAILS.glob("*.json")):
        shard = json.loads(path.read_text(encoding="utf-8"))
        for pair, detail in shard.items():
            for bp in detail.get("breakpointDetails", []):
                for iso in bp.get("isoforms", []):
                    if not iso.get("normalDetected"):
                        continue
                    rows.append({
                        "pair": pair,
                        "isoform_id": iso["id"],
                        "splice_type": iso.get("spliceType", "Unspecified"),
                        "normal_match_level": iso.get("normalMatchLevel", ""),
                        "normal_samples": iso.get("normalSampleIds", []),
                        "normal_sources": iso.get("normalCellTypeNames", []),
                        "normal_reads": int(iso.get("normalSupportReads", 0) or 0),
                    })
    return atlas, rows


def source_class(label: str) -> str:
    model_labels = {
        "FT194", "IOSE397", "THLE-3", "MCF 10A", "RPTEC/TERT1", "HBEC3kt",
        "HaCaT cell", "SHEE", "A2EN cell line", "H9-derived neural crest cells",
    }
    is_model = label in model_labels or label.startswith(("GM18", "GM19"))
    return "非肿瘤/永生化细胞模型" if is_model else "组织/分选细胞"


def save(fig: mpl.figure.Figure, stem: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for ext in ("png", "svg", "pdf"):
        kwargs = {"dpi": 300} if ext == "png" else {}
        fig.savefig(OUT / f"{stem}.{ext}", **kwargs)
    plt.close(fig)


def title(ax, main: str, sub: str) -> None:
    ax.set_title(main, loc="left", pad=28)
    ax.text(0, 1.015, sub, transform=ax.transAxes, ha="left", va="bottom",
            fontsize=13, color=GREY)


def fig_overview(atlas: dict, rows: list[dict]) -> None:
    total = int(atlas["counts"]["isoforms"])
    matched = len(rows)
    pairs = len({x["pair"] for x in rows})
    samples = len({s for x in rows for s in x["normal_samples"]})
    sources = len({s for x in rows for s in x["normal_sources"]})
    fig = plt.figure(figsize=(13.333, 7.5), layout="constrained")
    gs = fig.add_gridspec(2, 4, height_ratios=[0.36, 1])
    labels = [("197", "正常背景匹配 isoform"), (str(pairs), "融合基因对"),
              (str(samples), "正常样本"), (str(sources), "正常来源标签")]
    for j, (value, label) in enumerate(labels):
        ax = fig.add_subplot(gs[0, j]); ax.axis("off")
        ax.text(0.5, 0.62, value, ha="center", va="center", fontsize=34,
                weight="bold", color=BLUE)
        ax.text(0.5, 0.20, label, ha="center", va="center", fontsize=14, color=GREY)
    ax1 = fig.add_subplot(gs[1, :2])
    vals = [matched, total - matched]
    wedges, _ = ax1.pie(vals, startangle=90, counterclock=False,
                        colors=[ORANGE, LIGHT], wedgeprops={"width": 0.28, "edgecolor": "white"})
    ax1.text(0, 0.08, f"{matched / total:.2%}", ha="center", va="center",
             fontsize=32, weight="bold", color=INK)
    ax1.text(0, -0.17, f"{matched:,} / {total:,}", ha="center", fontsize=14, color=GREY)
    ax1.set_title("癌症 isoform 中的正常背景匹配比例", fontsize=19, weight="bold")
    ax2 = fig.add_subplot(gs[1, 2:])
    ax2.axis("off")
    ax2.text(0.02, 0.90, "严格匹配标准", fontsize=20, weight="bold")
    criteria = ["① 有方向的基因对相同", "② 两侧 breakpoint 均在 ±5 bp",
                "③ 内部 junction chain 兼容", "④ splice type 相同"]
    for i, item in enumerate(criteria):
        ax2.text(0.03, 0.72 - i * 0.15, item, fontsize=17,
                 bbox={"boxstyle": "round,pad=0.35", "facecolor": "#F4F7FB", "edgecolor": "none"})
    ax2.text(0.03, 0.07, "全部 197 个均为 GENE_PAIR_BREAKPOINT_CHAIN 层级",
             fontsize=13, color=GREEN, weight="bold")
    fig.suptitle("正常长读长数据中也出现的癌症融合 isoform", fontsize=27, weight="bold")
    save(fig, "01_overview")


def fig_top_pairs(rows: list[dict]) -> None:
    counts = Counter(x["pair"] for x in rows)
    top = counts.most_common(20)[::-1]
    fig, ax = plt.subplots(figsize=(13.333, 7.5), layout="constrained")
    y = np.arange(len(top))
    colors = [ORANGE if v >= 6 else BLUE for _, v in top]
    ax.barh(y, [v for _, v in top], color=colors, height=0.68)
    ax.set_yticks(y, [p.replace("|", "–") for p, _ in top])
    ax.set_xlabel("正常背景匹配 isoform 数")
    ax.set_xlim(0, max(v for _, v in top) * 1.15)
    ax.grid(axis="x", color=LIGHT, linewidth=0.8); ax.set_axisbelow(True)
    ax.spines[["top", "right", "left"]].set_visible(False)
    for yi, (_, v) in zip(y, top): ax.text(v + 0.25, yi, str(v), va="center", fontsize=12, weight="bold")
    title(ax, "正常背景匹配 isoform 最多的融合基因对（Top 20）",
          "条形从零开始；橙色表示 ≥6 个匹配 isoform")
    save(fig, "02_top20_gene_pairs")


def fig_sources(rows: list[dict]) -> None:
    incidence = defaultdict(set)
    for x in rows:
        for source in x["normal_sources"]: incidence[source].add(x["isoform_id"])
    top = sorted(((k, len(v)) for k, v in incidence.items()), key=lambda z: (-z[1], z[0]))[:20][::-1]
    fig, ax = plt.subplots(figsize=(13.333, 7.5), layout="constrained")
    y = np.arange(len(top))
    colors = [GREEN if source_class(k) == "组织/分选细胞" else PURPLE for k, _ in top]
    ax.barh(y, [v for _, v in top], color=colors, height=0.68)
    ax.set_yticks(y, [k for k, _ in top]); ax.set_xlabel("匹配 isoform 数")
    ax.set_xlim(0, max(v for _, v in top) * 1.15); ax.grid(axis="x", color=LIGHT); ax.set_axisbelow(True)
    ax.spines[["top", "right", "left"]].set_visible(False)
    for yi, (_, v) in zip(y, top): ax.text(v + 0.7, yi, str(v), va="center", fontsize=12, weight="bold")
    handles = [mpl.patches.Patch(color=GREEN, label="组织/分选细胞"),
               mpl.patches.Patch(color=PURPLE, label="非肿瘤/永生化细胞模型")]
    ax.legend(handles=handles, loc="lower right", frameon=False)
    title(ax, "正常来源中的 isoform 覆盖（Top 20）",
          "同一 isoform 可在多个来源出现，因此各条形不可相加")
    save(fig, "03_top20_normal_sources")


def fig_splice(rows: list[dict]) -> None:
    counts = Counter(x["splice_type"] for x in rows)
    labels = ["包含非参考剪接位点", "仅参考剪接位点"]
    values = [counts["INCL_NON_REF_SPLICE"], counts["ONLY_REF_SPLICE"]]
    fig, ax = plt.subplots(figsize=(13.333, 7.5), layout="constrained")
    wedges, _ = ax.pie(values, startangle=90, counterclock=False, colors=[BLUE, ORANGE],
                       wedgeprops={"width": 0.38, "edgecolor": "white", "linewidth": 3})
    ax.text(0, 0.08, str(sum(values)), ha="center", va="center", fontsize=36, weight="bold")
    ax.text(0, -0.16, "匹配 isoform", ha="center", fontsize=15, color=GREY)
    legend_labels = [f"{lab}  {v}（{v/sum(values):.1%}）" for lab, v in zip(labels, values)]
    ax.legend(wedges, legend_labels, loc="center left", bbox_to_anchor=(0.83, 0.5),
              frameon=False, fontsize=17)
    ax.set_title("正常背景匹配 isoform 的剪接类型", fontsize=26, weight="bold", pad=20)
    fig.text(0.5, 0.06, "注：INCL_NON_REF_SPLICE 是流程分类，不等同于异常或功能性剪接",
             ha="center", fontsize=13, color=GREY)
    save(fig, "04_splice_type")


def fig_heatmap(rows: list[dict]) -> None:
    pair_counts = Counter(x["pair"] for x in rows)
    source_incidence = defaultdict(set)
    for x in rows:
        for source in x["normal_sources"]: source_incidence[source].add(x["isoform_id"])
    pairs = [x for x, _ in pair_counts.most_common(15)]
    sources = [x for x, _ in sorted(source_incidence.items(), key=lambda z: -len(z[1]))[:15]]
    matrix = np.zeros((len(pairs), len(sources)), dtype=int)
    pidx, sidx = {x: i for i, x in enumerate(pairs)}, {x: i for i, x in enumerate(sources)}
    seen = defaultdict(set)
    for x in rows:
        if x["pair"] not in pidx: continue
        for source in x["normal_sources"]:
            if source in sidx: seen[(x["pair"], source)].add(x["isoform_id"])
    for (pair, source), ids in seen.items(): matrix[pidx[pair], sidx[source]] = len(ids)
    fig, ax = plt.subplots(figsize=(13.333, 7.5), layout="constrained")
    cmap = mpl.colors.LinearSegmentedColormap.from_list("white_blue", ["#F5F7FA", SKY, BLUE])
    im = ax.imshow(matrix, cmap=cmap, aspect="auto", vmin=0, vmax=max(1, matrix.max()))
    ax.set_yticks(range(len(pairs)), [x.replace("|", "–") for x in pairs])
    ax.set_xticks(range(len(sources)), sources, rotation=42, ha="right")
    for i in range(matrix.shape[0]):
        for j in range(matrix.shape[1]):
            if matrix[i, j]: ax.text(j, i, str(matrix[i, j]), ha="center", va="center",
                                     fontsize=9, color="white" if matrix[i, j] > matrix.max()/2 else INK)
    cbar = fig.colorbar(im, ax=ax, shrink=0.8, pad=0.02); cbar.set_label("匹配 isoform 数")
    title(ax, "主要融合基因对在正常来源中的分布",
          "Top 15 基因对 × Top 15 正常来源；数字为不同匹配 isoform 数")
    save(fig, "05_pair_source_heatmap")


def write_tables(rows: list[dict]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    pair_counts = Counter(x["pair"] for x in rows)
    source_ids = defaultdict(set)
    for x in rows:
        for source in x["normal_sources"]: source_ids[source].add(x["isoform_id"])
    with (OUT / "figure_data_gene_pairs.csv").open("w", newline="", encoding="utf-8-sig") as h:
        w = csv.writer(h); w.writerow(["directed_gene_pair", "matched_isoforms"])
        w.writerows(pair_counts.most_common())
    with (OUT / "figure_data_normal_sources.csv").open("w", newline="", encoding="utf-8-sig") as h:
        w = csv.writer(h); w.writerow(["normal_source", "source_class", "matched_isoforms"])
        w.writerows((k, source_class(k), len(v)) for k, v in sorted(source_ids.items(), key=lambda z: -len(z[1])))


def main() -> None:
    set_style()
    atlas, rows = load_rows()
    assert len(rows) == 197, f"Expected 197 matched isoforms, found {len(rows)}"
    assert {x["normal_match_level"] for x in rows} == {"GENE_PAIR_BREAKPOINT_CHAIN"}
    write_tables(rows)
    fig_overview(atlas, rows)
    fig_top_pairs(rows)
    fig_sources(rows)
    fig_splice(rows)
    fig_heatmap(rows)
    print(f"Wrote figures to {OUT}")


if __name__ == "__main__":
    main()
