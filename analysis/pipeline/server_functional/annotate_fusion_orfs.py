#!/usr/bin/env python3
"""Annotate TransDecoder ORFs with fusion-junction and approximate NMD status."""
from __future__ import annotations

import argparse
import csv
import gzip
import re
from collections import defaultdict
from pathlib import Path


ATTR_RE = re.compile(r'([^=;\s]+)=([^;]+)')
PEP_META_RE = re.compile(
    r"type:(?P<orf_type>\S+).*?len:(?P<aa_len>\d+).*?score=(?P<score>[-+0-9.eE]+)"
)


def clean(value) -> str:
    return "" if value is None else str(value).strip()


def integer(value, default=None):
    try:
        return int(float(clean(value)))
    except (TypeError, ValueError):
        return default


def open_text(path: Path, mode: str = "rt"):
    if str(path).endswith(".gz"):
        return gzip.open(path, mode, encoding="utf-8", newline="")
    return path.open(mode.replace("t", ""), encoding="utf-8", newline="")


def read_manifest(path: Path) -> dict[str, dict]:
    with open_text(path) as handle:
        rows = {row["isoform_id"]: row for row in csv.DictReader(handle, delimiter="\t")}
    return rows


def read_id_map(path: Path) -> dict[str, str]:
    with open_text(path) as handle:
        return {
            row["transdecoder_transcript_id"]: row["isoform_id"]
            for row in csv.DictReader(handle, delimiter="\t")
        }


def read_blocks(path: Path) -> dict[str, list[dict]]:
    result = defaultdict(list)
    with open_text(path) as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            result[row["isoform_id"]].append(row)
    for rows in result.values():
        rows.sort(key=lambda row: int(row["block_index"]))
    return result


def parse_attributes(text: str) -> dict[str, str]:
    return {key: value for key, value in ATTR_RE.findall(text)}


def read_gff_orfs(path: Path) -> dict[str, dict]:
    """Read transcript-coordinate CDS bounds from TransDecoder GFF3."""
    result: dict[str, dict] = {}
    with open_text(path) as handle:
        for raw in handle:
            if not raw.strip() or raw.startswith("#"):
                continue
            fields = raw.rstrip("\n").split("\t")
            if len(fields) < 9 or fields[2] != "CDS":
                continue
            attrs = parse_attributes(fields[8])
            orf_id = clean(attrs.get("Parent") or attrs.get("ID"))
            if not orf_id:
                continue
            transcript_id = fields[0]
            start, end = int(fields[3]), int(fields[4])
            record = result.setdefault(orf_id, {
                "orf_id": orf_id,
                "isoform_id": transcript_id,
                "cds_start": start,
                "cds_end": end,
                "strand": fields[6],
            })
            record["cds_start"] = min(record["cds_start"], start)
            record["cds_end"] = max(record["cds_end"], end)
    return result


def read_peptide_metadata(path: Path) -> dict[str, dict]:
    result = {}
    with open_text(path) as handle:
        for raw in handle:
            if not raw.startswith(">"):
                continue
            text = raw[1:].strip()
            orf_id = text.split()[0]
            match = PEP_META_RE.search(text)
            result[orf_id] = {
                "orf_type": match.group("orf_type") if match else "UNKNOWN",
                "protein_length_aa": int(match.group("aa_len")) if match else "",
                "transdecoder_score": match.group("score") if match else "",
            }
    return result


def read_best_hits(path: Path | None) -> dict[str, dict]:
    if path is None or not path.is_file() or path.stat().st_size == 0:
        return {}
    result = {}
    with open_text(path) as handle:
        for row in csv.reader(handle, delimiter="\t"):
            if len(row) < 12:
                continue
            query = row[0]
            hit = {
                "swissprot_hit": row[1], "swissprot_pident": row[2],
                "swissprot_alignment_length": row[3], "swissprot_evalue": row[10],
                "swissprot_bitscore": row[11],
            }
            if query not in result or float(hit["swissprot_bitscore"]) > float(result[query]["swissprot_bitscore"]):
                result[query] = hit
    return result


def approximate_nmd(orf_type: str, cds_end: int, blocks: list[dict]) -> tuple[str, str]:
    """Apply the 55-nt rule using the last projected exon-block junction.

    This is an annotation-level approximation.  A projected block boundary is
    not guaranteed to carry an exon-junction complex, so the result is labelled
    as likely/unlikely/uncertain rather than as a definitive NMD call.
    """
    if orf_type in {"3prime_partial", "internal", "UNKNOWN"}:
        return "NMD_UNCERTAIN", "ORF_HAS_NO_RELIABLE_STOP"
    if len(blocks) < 2:
        return "NMD_UNCERTAIN", "NO_DOWNSTREAM_EXON_STRUCTURE"
    last_junction = int(blocks[-2]["transcript_end"])
    distance = last_junction - cds_end
    if distance > 55:
        return "NMD_LIKELY", f"STOP_{distance}_NT_UPSTREAM_OF_LAST_JUNCTION"
    return "NMD_UNLIKELY", f"STOP_NOT_MORE_THAN_55_NT_UPSTREAM:{distance}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--blocks", required=True, type=Path)
    parser.add_argument("--id-map", required=True, type=Path)
    parser.add_argument("--gff3", required=True, type=Path)
    parser.add_argument("--peptides", required=True, type=Path)
    parser.add_argument("--blastp", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    manifest = read_manifest(args.manifest)
    id_map = read_id_map(args.id_map)
    blocks = read_blocks(args.blocks)
    orfs = read_gff_orfs(args.gff3)
    peptide_meta = read_peptide_metadata(args.peptides)
    hits = read_best_hits(args.blastp)
    output_rows = []

    for orf_id, orf in sorted(orfs.items(), key=lambda item: (item[1]["isoform_id"], item[0])):
        transdecoder_transcript_id = orf["isoform_id"]
        isoform_id = id_map.get(transdecoder_transcript_id)
        if isoform_id is None:
            raise KeyError(f"TransDecoder identifier absent from ID map: {transdecoder_transcript_id}")
        info = manifest.get(isoform_id)
        if info is None:
            raise KeyError(f"TransDecoder transcript absent from manifest: {isoform_id}")
        offset = integer(info["junction_offset_0based_boundary"])
        cds_start, cds_end = orf["cds_start"], orf["cds_end"]
        crosses = offset is not None and cds_start <= offset and cds_end >= offset + 1
        left_coding_nt = max(0, min(cds_end, offset or 0) - cds_start + 1) if crosses else 0
        junction_phase = left_coding_nt % 3 if crosses else ""
        meta = peptide_meta.get(orf_id, {})
        orf_type = meta.get("orf_type", "UNKNOWN")
        nmd_status, nmd_reason = approximate_nmd(orf_type, cds_end, blocks.get(isoform_id, []))
        output_rows.append({
            "isoform_id": isoform_id,
            "orf_id": orf_id,
            "transdecoder_transcript_id": transdecoder_transcript_id,
            "gene_pair_id": info.get("gene_pair_id", ""),
            "fusion_name": info.get("fusion_name", ""),
            "left_gene": info.get("left_gene", ""),
            "right_gene": info.get("right_gene", ""),
            "normal_tag": info.get("normal_tag", ""),
            "cds_start_1based": cds_start,
            "cds_end_1based": cds_end,
            "cds_length_nt": cds_end - cds_start + 1,
            "junction_offset_0based_boundary": offset,
            "orf_crosses_fusion_junction": str(bool(crosses)).upper(),
            "junction_phase": junction_phase,
            "junction_phase_definition": "LEFT_CODING_NT_MOD_3",
            "orf_type": orf_type,
            "protein_length_aa": meta.get("protein_length_aa", ""),
            "transdecoder_score": meta.get("transdecoder_score", ""),
            "nmd_status": nmd_status,
            "nmd_reason": nmd_reason,
            **hits.get(orf_id, {}),
        })

    fields = []
    for row in output_rows:
        for field in row:
            if field not in fields:
                fields.append(field)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with open_text(args.output, "wt") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader(); writer.writerows(output_rows)
    crossing = sum(row["orf_crosses_fusion_junction"] == "TRUE" for row in output_rows)
    print(f"Annotated {len(output_rows):,} ORFs; {crossing:,} cross the fusion junction")


if __name__ == "__main__":
    main()
