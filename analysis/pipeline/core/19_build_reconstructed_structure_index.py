"""Summarize read-supported breakpoint/splice structures for the site explorer."""

import argparse
import json
from pathlib import Path


def chain_key(blocks):
    parts = []
    for index, block in enumerate(blocks):
        first = index == 0
        last = index == len(blocks) - 1
        plus = block["strand"] == "+"
        start = "terminal" if (first and plus) or (last and not plus) else block["start"]
        end = "terminal" if (first and not plus) or (last and plus) else block["end"]
        parts.append(f"{start}-{end}:{block['strand']}")
    return "|".join(parts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--details-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    groups = {}
    for path in sorted(args.details_dir.glob("*.json")):
        shard = json.loads(path.read_text(encoding="utf-8"))
        for pair_id, records in shard.items():
            breakpoints = set()
            structures = set()
            for row in records:
                breakpoint = (row["projectedLeftBreakpoint"], row["projectedRightBreakpoint"])
                breakpoints.add(breakpoint)
                structures.add((*breakpoint, chain_key(row["leftBlocks"]), chain_key(row["rightBlocks"])))
            groups[pair_id] = {
                "sampleRecords": len(records),
                "breakpoints": len(breakpoints),
                "spliceStructures": len(structures),
            }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(groups, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"genePairs": len(groups), "sampleRecords": sum(x["sampleRecords"] for x in groups.values()), "spliceStructures": sum(x["spliceStructures"] for x in groups.values())}))


if __name__ == "__main__":
    main()
