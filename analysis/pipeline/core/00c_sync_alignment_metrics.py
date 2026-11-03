#!/usr/bin/env python3
"""Synchronize cancer alignment metrics from the reviewed workbook into TSV metadata."""
from __future__ import annotations

import argparse
import csv
import math
from pathlib import Path

from openpyxl import load_workbook


FIELDS = ("total_reads", "mapped_reads", "mapping_rate")


def clean(value: object) -> str:
    return str(value or "").strip()


def positive_integer(value: object, label: str, sample_id: str) -> int:
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{sample_id}: invalid {label}: {value!r}") from error
    if not math.isfinite(number) or number <= 0 or not number.is_integer():
        raise ValueError(f"{sample_id}: invalid {label}: {value!r}")
    return int(number)


def rate(value: object, sample_id: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{sample_id}: invalid mapping_rate: {value!r}") from error
    if not math.isfinite(number) or not 0 <= number <= 1:
        raise ValueError(f"{sample_id}: mapping_rate must be a fraction in [0,1]")
    return number


def read_workbook(path: Path, sheet_name: str) -> dict[str, dict[str, object]]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook[sheet_name]
        rows = sheet.iter_rows(values_only=True)
        header = [clean(value) for value in next(rows)]
        indexes = {name: header.index(name) for name in ("sampleID", "type", *FIELDS)}
        metrics: dict[str, dict[str, object]] = {}
        for values in rows:
            sample_id = clean(values[indexes["sampleID"]])
            if not sample_id or clean(values[indexes["type"]]).lower() != "cancer":
                continue
            if sample_id in metrics:
                raise ValueError(f"Duplicate cancer sampleID in workbook: {sample_id}")
            total = positive_integer(values[indexes["total_reads"]], "total_reads", sample_id)
            mapped = positive_integer(values[indexes["mapped_reads"]], "mapped_reads", sample_id)
            mapping_rate = rate(values[indexes["mapping_rate"]], sample_id)
            if mapped > total:
                raise ValueError(f"{sample_id}: mapped_reads exceeds total_reads")
            if abs(mapped / total - mapping_rate) > 0.00011:
                raise ValueError(f"{sample_id}: mapping_rate disagrees with mapped/total")
            metrics[sample_id] = {
                "total_reads": total,
                "mapped_reads": mapped,
                "mapping_rate": mapping_rate,
            }
        return metrics
    finally:
        workbook.close()


def synchronize(workbook: Path, metadata: Path, output: Path, sheet_name: str = "Sheet1") -> int:
    metrics = read_workbook(workbook, sheet_name)
    with metadata.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)
    missing_fields = [field for field in ("sample_id", *FIELDS) if field not in fieldnames]
    if missing_fields:
        raise ValueError(f"Metadata missing fields: {', '.join(missing_fields)}")
    metadata_ids = [clean(row["sample_id"]) for row in rows]
    if len(metadata_ids) != len(set(metadata_ids)):
        raise ValueError("Duplicate sample_id in metadata")
    missing = sorted(set(metadata_ids) - set(metrics))
    extra = sorted(set(metrics) - set(metadata_ids))
    if missing or extra:
        raise ValueError(f"Sample mismatch; missing_from_workbook={missing}, extra_in_workbook={extra}")
    for row in rows:
        values = metrics[clean(row["sample_id"])]
        row["total_reads"] = str(values["total_reads"])
        row["mapped_reads"] = str(values["mapped_reads"])
        row["mapping_rate"] = f"{values['mapping_rate']:.4f}"
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(output)
    return len(rows)


def main() -> None:
    root = Path(__file__).resolve().parents[3]
    parser = argparse.ArgumentParser()
    parser.add_argument("--workbook", type=Path,
                        default=root / "outputs/sample_alignment_metrics/样本信息比对_含比对指标.xlsx")
    parser.add_argument("--metadata", type=Path,
                        default=root / "analysis/result/00.cancer_samples/00_cancer_sample_metadata.tsv")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--sheet", default="Sheet1")
    args = parser.parse_args()
    output = args.output or args.metadata
    count = synchronize(args.workbook.resolve(), args.metadata.resolve(), output.resolve(), args.sheet)
    print(f"Updated {count} cancer samples: {output.resolve()}")


if __name__ == "__main__":
    main()
