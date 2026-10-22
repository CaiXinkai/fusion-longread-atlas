"""Export filtered cancer/normal sample statistics for the public site."""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from statistics import median


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INPUT = ROOT / "analysis" / "result" / "02.cancer_normal_fusion_burden_ctat_ffpm0_plus_hc3" / "02_sample_fusion_burden.tsv"
DEFAULT_OUTPUT = ROOT / "docs" / "data" / "statistics.json"


def number(value: str | None, cast=float):
    try:
        return cast(value or 0)
    except (TypeError, ValueError):
        return cast(0)


def median_or_zero(values):
    return median(values) if values else 0


def summarize(rows):
    return {
        "samples": len(rows),
        "genePairs": sum(row["genePairs"] for row in rows),
        "breakpoints": sum(row["breakpoints"] for row in rows),
        "isoforms": sum(row["isoforms"] for row in rows),
        "medianGenePairs": median_or_zero([row["genePairs"] for row in rows]),
        "medianBreakpoints": median_or_zero([row["breakpoints"] for row in rows]),
        "medianIsoforms": median_or_zero([row["isoforms"] for row in rows]),
        "medianGenePairsPerMillion": median_or_zero([row["genePairsPerMillion"] for row in rows]),
        "medianBreakpointsPerMillion": median_or_zero([row["breakpointsPerMillion"] for row in rows]),
        "medianIsoformsPerMillion": median_or_zero([row["isoformsPerMillion"] for row in rows]),
        "medianMappingRate": median_or_zero([row["mappingRate"] for row in rows]),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    with args.input.open(encoding="utf-8-sig", newline="") as handle:
        raw_rows = list(csv.DictReader(handle, delimiter="\t"))

    samples = []
    for raw in raw_rows:
        row = {
            "id": raw["sample_id"], "cohort": raw["cohort"], "cellLine": raw["cell_line"],
            "cancer": raw["cancer"], "project": raw["project"], "platform": raw["platform"],
            "genePairs": number(raw["gene_pair_count"], int), "breakpoints": number(raw["breakpoint_count"], int),
            "isoforms": number(raw["isoform_count"], int), "totalReads": number(raw["total_reads"], int),
            "mappedReads": number(raw["mapped_reads"], int), "mappingRate": number(raw["mapping_rate"]),
            "genePairsPerMillion": number(raw["gene_pairs_per_million_mapped"]),
            "breakpointsPerMillion": number(raw["breakpoints_per_million_mapped"]),
            "isoformsPerMillion": number(raw["isoforms_per_million_mapped"]),
        }
        if row["isoforms"] > 0:
            samples.append(row)

    by_cohort = defaultdict(list)
    by_cancer = defaultdict(list)
    for sample in samples:
        by_cohort[sample["cohort"]].append(sample)
        by_cancer[(sample["cohort"], sample["cancer"] or "Unspecified")].append(sample)

    cohorts = []
    for cohort in ("Cancer", "Normal"):
        rows = by_cohort.get(cohort, [])
        item = {"cohort": cohort, **summarize(rows)}
        item["cellLines"] = len({row["cellLine"] for row in rows if row["cellLine"]})
        item["cancerTypes"] = len({row["cancer"] for row in rows if row["cancer"]})
        cohorts.append(item)

    cancer_groups = [
        {"cohort": cohort, "cancer": cancer, **summarize(rows)}
        for (cohort, cancer), rows in by_cancer.items()
    ]
    cancer_groups.sort(key=lambda item: (item["cohort"] != "Cancer", -item["samples"], item["cancer"]))
    samples.sort(key=lambda row: (row["cohort"] != "Cancer", -row["isoforms"], row["id"]))

    output = {
        "meta": {
            "source": str(args.input.relative_to(ROOT)).replace("\\", "/"),
            "filter": "isoform_count > 0",
            "filterDescription": "Samples with zero identified fusion isoforms are excluded.",
        },
        "summary": {
            "inputSamples": len(raw_rows), "retainedSamples": len(samples),
            "excludedZeroIdentificationSamples": len(raw_rows) - len(samples), "cohorts": cohorts,
        },
        "byCancer": cancer_groups, "samples": samples,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


if __name__ == "__main__":
    main()
