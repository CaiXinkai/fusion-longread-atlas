"""Build the browser index from published sample-level reconstructions."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "docs/data"
OUTPUT = ROOT / "genome-browser/isoforms.json"


def main():
    evidence = json.loads((OUTPUT.parent / "prototype.json").read_text(encoding="utf-8"))
    groups = {}
    for shard in sorted((ROOT / "sample-reconstructed-details").glob("[0-9][0-9].json")):
        for rows in json.loads(shard.read_text(encoding="utf-8")).values():
            for row in rows:
                if row.get("sequence"):
                    groups.setdefault(row["isoformId"], []).append(row)

    def has_bam(row):
        return (
            row["sampleId"] == evidence["sampleId"]
            and row["nrIsoformId"] == evidence["isoformId"]
            and row["projectedLeftBreakpoint"] == evidence["left"]["breakpoint"]
            and row["projectedRightBreakpoint"] == evidence["right"]["breakpoint"]
        )

    catalog = []
    for isoform_id, rows in sorted(groups.items()):
        by_sample = {}
        for row in sorted(rows, key=lambda row: (
            not has_bam(row), -(row.get("modalChainSupportReads") or 0),
            row["sampleId"], row["sequenceSha256"],
        )):
            by_sample.setdefault(row["sampleId"], row)
        row = next(iter(by_sample.values()))
        catalog.append({
            "id": isoform_id,
            "sequenceId": "SHA256:" + row["sequenceSha256"],
            "pairId": row["pairId"],
            "fusion": row["pairId"].replace("|", "--"),
            "rnaFusionJunction": row["projectedLeftBreakpoint"] + "->" + row["projectedRightBreakpoint"],
            "length": row["sequenceLength"],
            "supportReads": row.get("modalChainSupportReads"),
            "spliceType": isoform_id.split("|", 6)[5] if isoform_id.count("|") >= 5 else None,
            "sampleId": row["sampleId"],
            "sampleIds": sorted({item["sampleId"] for item in rows}),
            "aliases": sorted({item["nrIsoformId"] for item in rows if item.get("nrIsoformId")}),
            "bam": has_bam(row),
            "samples": [{
                "sampleId": sample["sampleId"],
                "sourceId": sample["nrIsoformId"],
                "sequenceId": "SHA256:" + sample["sequenceSha256"],
                "rnaFusionJunction": sample["projectedLeftBreakpoint"] + "->" + sample["projectedRightBreakpoint"],
                "length": sample["sequenceLength"],
                "supportReads": sample.get("modalChainSupportReads"),
                "blocks": [
                    [[block["start"], block["end"]] for block in sample[side]]
                    for side in ("leftBlocks", "rightBlocks")
                ],
                "bam": has_bam(sample),
            } for sample in sorted(by_sample.values(), key=lambda sample: sample["sampleId"])],
        })
    if not catalog or sum(item["bam"] for item in catalog) != 1:
        raise ValueError("Expected a nonempty catalog with exactly one published BAM match")
    OUTPUT.write_text(json.dumps(catalog, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{len(catalog):,} isoforms")


if __name__ == "__main__":
    main()
