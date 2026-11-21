#!/usr/bin/env python3
"""Classify junction-crossing fusion ORFs using parental transcript CDS phases.

``junction_phase`` from :mod:`annotate_fusion_orfs` describes the *de novo*
TransDecoder ORF only.  It is deliberately not used here as a synonym for
in-frame.  This program maps the two RNA-fusion-facing genomic nucleotides to
the CDS of the transcript models selected while the reference-guided sequence
was reconstructed.  A call is made only when both coordinates are coding in
their respective parental models:

* ``IN_FRAME``: phase after the retained 5-prime nucleotide equals phase
  before the first retained 3-prime nucleotide;
* ``FRAME_SHIFT``: the two phases differ;
* ``UNRESOLVED``: the model, CDS, or junction mapping is insufficient.

The output is an isoform-level table suitable for separate import as a
computational annotation.  It intentionally retains non-crossing ORFs as
``NOT_APPLICABLE`` rather than silently treating them as frame shifts.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path


ATTR = re.compile(r'([^=;\s]+) "([^"]*)"')


def clean(value: object) -> str:
    return "" if value is None else str(value).strip()


def open_text(path: Path):
    return gzip.open(path, "rt", encoding="utf-8", newline="") if path.suffix == ".gz" else path.open("r", encoding="utf-8", newline="")


def attrs(text: str) -> dict[str, str]:
    return dict(ATTR.findall(text))


def strip_version(identifier: str) -> str:
    return clean(identifier).split(".", 1)[0]


@dataclass
class Transcript:
    transcript_id: str
    gene_name: str = ""
    gene_type: str = ""
    strand: str = ""
    cds: list[tuple[int, int]] = field(default_factory=list)

    def finalize(self) -> None:
        self.cds.sort(reverse=self.strand == "-")

    def coding_offset(self, position: int) -> int | None:
        """Return 0-based CDS offset of one genomic base in transcript order."""
        offset = 0
        for start, end in self.cds:
            length = end - start + 1
            if start <= position <= end:
                return offset + (position - start if self.strand == "+" else end - position)
            offset += length
        return None


def load_cds(gtf: Path, wanted: set[str]) -> dict[str, Transcript]:
    """Read CDS rows only for terminal transcript IDs used in this release."""
    models: dict[str, Transcript] = {}
    with open_text(gtf) as handle:
        for raw in handle:
            if not raw or raw.startswith("#"):
                continue
            fields = raw.rstrip("\n").split("\t")
            if len(fields) != 9 or fields[2] != "CDS":
                continue
            meta = attrs(fields[8])
            tx_id = clean(meta.get("transcript_id"))
            if strip_version(tx_id) not in wanted:
                continue
            model = models.setdefault(strip_version(tx_id), Transcript(
                transcript_id=tx_id,
                gene_name=clean(meta.get("gene_name")),
                gene_type=clean(meta.get("gene_type") or meta.get("gene_biotype")),
                strand=fields[6],
            ))
            model.cds.append((int(fields[3]), int(fields[4])))
    for model in models.values():
        model.finalize()
    return models


def read_manifest(path: Path) -> dict[str, dict]:
    with open_text(path) as handle:
        return {row["isoform_id"]: row for row in csv.DictReader(handle, delimiter="\t")}


def read_blocks(path: Path) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    with open_text(path) as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            grouped.setdefault(row["isoform_id"], []).append(row)
    for rows in grouped.values():
        rows.sort(key=lambda item: int(item["block_index"]))
    return grouped


def read_orfs(path: Path) -> list[dict]:
    with open_text(path) as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def read_exported_orfs(path: Path) -> list[dict]:
    """Recover final ORF rows from the portable annotation-exchange TSV."""
    result = []
    with open_text(path) as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            if clean(row.get("entity_type")) != "isoform" or clean(row.get("annotation_type")) != "orf_prediction":
                continue
            value = json.loads(row["annotation_value"])
            value["isoform_id"] = row["entity_id"]
            result.append(value)
    return result


def terminal_ids(record: dict) -> tuple[str, str]:
    pieces = clean(record.get("terminal_transcript_ids")).split("|")
    return ((pieces[0] if pieces else ""), (pieces[1] if len(pieces) > 1 else ""))


def junction_coordinates(rows: list[dict]) -> tuple[int | None, int | None]:
    left = [row for row in rows if clean(row.get("parental_side")).lower() == "left"]
    right = [row for row in rows if clean(row.get("parental_side")).lower() == "right"]
    if not left or not right:
        return None, None
    # Blocks are already in RNA-transcript order.  The left-side last base and
    # right-side first base are therefore the two RNA-fusion-facing positions.
    def facing(row: dict, is_left: bool) -> int:
        start, end, strand = int(row["genomic_start"]), int(row["genomic_end"]), row["genomic_strand"]
        if is_left:
            return end if strand == "+" else start
        return start if strand == "+" else end
    return facing(left[-1], True), facing(right[0], False)


def classify(orf: dict, record: dict | None, rows: list[dict], models: dict[str, Transcript]) -> dict:
    base = {
        "isoform_id": clean(orf.get("isoform_id")), "orf_id": clean(orf.get("orf_id")),
        "orf_crosses_fusion_junction": clean(orf.get("orf_crosses_fusion_junction")),
        "frame_class": "UNRESOLVED", "frame_reason": "", "left_transcript_id": "",
        "right_transcript_id": "", "left_cds_phase_after": "", "right_cds_phase_before": "",
    }
    if base["orf_crosses_fusion_junction"].upper() != "TRUE":
        base.update(frame_class="NOT_APPLICABLE", frame_reason="ORF_DOES_NOT_CROSS_RNA_FUSION_JUNCTION")
        return base
    if record is None:
        base["frame_reason"] = "ISOFORM_ABSENT_FROM_FUNCTIONAL_MANIFEST"
        return base
    left_id, right_id = terminal_ids(record)
    base.update(left_transcript_id=left_id, right_transcript_id=right_id)
    if not left_id or not right_id:
        base["frame_reason"] = "MISSING_TERMINAL_TRANSCRIPT_MODEL"
        return base
    left, right = models.get(strip_version(left_id)), models.get(strip_version(right_id))
    if left is None or right is None:
        base["frame_reason"] = "TERMINAL_TRANSCRIPT_WITHOUT_CDS_IN_GTF"
        return base
    left_pos, right_pos = junction_coordinates(rows)
    if left_pos is None or right_pos is None:
        base["frame_reason"] = "MISSING_PROJECTED_JUNCTION_BLOCK"
        return base
    left_offset, right_offset = left.coding_offset(left_pos), right.coding_offset(right_pos)
    if left_offset is None or right_offset is None:
        base["frame_reason"] = "RNA_JUNCTION_OUTSIDE_PARENTAL_CDS"
        return base
    left_phase, right_phase = (left_offset + 1) % 3, right_offset % 3
    base.update(left_cds_phase_after=left_phase, right_cds_phase_before=right_phase)
    base.update(
        frame_class="IN_FRAME" if left_phase == right_phase else "FRAME_SHIFT",
        frame_reason="PARENTAL_CDS_PHASES_MATCH" if left_phase == right_phase else "PARENTAL_CDS_PHASES_DIFFER",
    )
    return base


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--orf-annotation", type=Path,
                        help="Canonical fusion_orf_annotation.tsv(.gz) from the server workflow")
    source.add_argument("--functional-annotations", type=Path,
                        help="Portable fusion_functional_annotations.tsv(.gz) when the canonical ORF TSV is not local")
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--blocks", required=True, type=Path)
    parser.add_argument("--gtf", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    orfs = read_orfs(args.orf_annotation) if args.orf_annotation else read_exported_orfs(args.functional_annotations)
    manifest, blocks = read_manifest(args.manifest), read_blocks(args.blocks)
    wanted = {strip_version(tx) for row in manifest.values() for tx in terminal_ids(row) if tx}
    models = load_cds(args.gtf, wanted)
    rows = [classify(orf, manifest.get(clean(orf.get("isoform_id"))), blocks.get(clean(orf.get("isoform_id")), []), models) for orf in orfs]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    fields = list(rows[0]) if rows else []
    with args.output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader(); writer.writerows(rows)
    counts = Counter(row["frame_class"] for row in rows)
    report = {"all_predicted_orfs": len(rows), **counts,
              "strictly_classifiable_crossing_orfs": counts["IN_FRAME"] + counts["FRAME_SHIFT"],
              "gtf": str(args.gtf), "output": str(args.output)}
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
