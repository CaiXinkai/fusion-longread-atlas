#!/usr/bin/env python3
"""Export FFPM for the current sequence-supported sample-level catalogue."""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path


def chain(blocks):
    parts = []
    for i, block in enumerate(blocks):
        first, last = i == 0, i == len(blocks) - 1
        plus = block["strand"] == "+"
        start = "terminal" if (first and plus) or (last and not plus) else block["start"]
        end = "terminal" if (first and not plus) or (last and plus) else block["end"]
        parts.append(f"{start}-{end}:{block['strand']}")
    return "|".join(parts)


def structure_key(row):
    return (f"{row['projectedLeftBreakpoint']}|{row['projectedRightBreakpoint']}|"
            f"{chain(row['leftBlocks'])}//{chain(row['rightBlocks'])}")


def export(details_dir: Path, statistics_path: Path, output: Path):
    statistics = json.loads(statistics_path.read_text(encoding="utf-8"))
    samples = {row["id"]: row for row in statistics["samples"] if row["cohort"] == "Cancer"}
    groups = defaultdict(lambda: defaultdict(list))
    source_rows = 0
    for shard in sorted(details_dir.glob("[0-9][0-9].json")):
        for pair_id, records in json.loads(shard.read_text(encoding="utf-8")).items():
            for row in records:
                if row["sampleId"] not in samples:
                    raise ValueError(f"Missing cancer-sample metadata: {row['sampleId']}")
                if row.get("sequence"):
                    groups[pair_id][row["isoformId"]].append(row)
                else:
                    continue
                source_rows += 1
    if source_rows != 16158:
        raise ValueError(f"Expected 16158 sequence-supported calls; found {source_rows}")
    result = {"definition": "modal-chain supporting reads per million mapped reads", "groupBy": "isoformId", "sourceCalls": source_rows,
              "sampleDenominatorSource": str(statistics_path).replace('\\', '/'), "pairs": {}}
    for pair_id, structures in sorted(groups.items()):
        exported = []
        for key, records in structures.items():
            by_sample = defaultdict(list)
            for row in records:
                by_sample[row["sampleId"]].append(row)
            sample_rows = []
            for sample_id, calls in sorted(by_sample.items()):
                # A call can be duplicated after cross-sample structural collapse. Its
                # read membership is unavailable here, so max avoids double-counting.
                reads = max(int(call.get("modalChainSupportReads") or 0) for call in calls)
                mapped = int(samples[sample_id].get("mappedReads") or 0)
                sample_rows.append({"sampleId": sample_id, "reads": reads,
                                    "ffpm": reads * 1_000_000 / mapped if mapped > 0 else None,
                                    "sourceCalls": len(calls)})
            exemplar = max(records, key=lambda row: (int(row.get("modalChainSupportReads") or 0),
                                                      int(row.get("sequenceLength") or 0)))
            exported.append({"id": key, "breakpoint": f"{exemplar['projectedLeftBreakpoint']} → {exemplar['projectedRightBreakpoint']}",
                             "spliceType": f"{exemplar['projectedLeftBreakpoint']} → {exemplar['projectedRightBreakpoint']}",
                             "samples": sample_rows, "sourceCalls": len(records),
                             "supportReads": sum(row["reads"] for row in sample_rows)})
        exported.sort(key=lambda row: (-row["supportReads"], row["id"]))
        result["pairs"][pair_id] = exported
    result["structures"] = sum(len(rows) for rows in result["pairs"].values())
    result["samplesWithMissingDenominator"] = sorted({row["sampleId"] for rows in result["pairs"].values()
                                                       for structure in rows for row in structure["samples"] if row["ffpm"] is None})
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("sourceCalls", "structures", "samplesWithMissingDenominator")}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--details-dir", type=Path, default=Path("docs/data/sample-reconstructed-details"))
    parser.add_argument("--statistics", type=Path, default=Path("docs/data/statistics.json"))
    parser.add_argument("--output", type=Path, default=Path("docs/data/reconstructed-expression.json"))
    args = parser.parse_args()
    export(args.details_dir, args.statistics, args.output)
