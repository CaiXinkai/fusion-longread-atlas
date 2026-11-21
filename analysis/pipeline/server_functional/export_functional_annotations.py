#!/usr/bin/env python3
"""Convert completed TransDecoder/Pfam results to versioned database annotations.

The output is compatible with ``16_import_external_annotations.py``.  It
keeps ORF prediction, junction status, approximate NMD status, top Swiss-Prot
hit and Pfam domains as separate computational annotations on each isoform.
No domain-retention/disruption interpretation is inferred from these data.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
from collections import Counter
from pathlib import Path


def open_text(path: Path, mode: str = "rt"):
    if path.suffix == ".gz":
        return gzip.open(path, mode, encoding="utf-8", newline="")
    return path.open(mode.replace("t", ""), encoding="utf-8", newline="")


def clean(value: object) -> str:
    return "" if value is None else str(value).strip()


def as_json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def add(rows: list[dict], isoform_id: str, annotation_type: str,
        annotation_value: str, source_record_id: str) -> None:
    if annotation_value:
        rows.append({
            "entity_type": "isoform",
            "entity_id": isoform_id,
            "annotation_type": annotation_type,
            "annotation_value": annotation_value,
            "evidence_level": "COMPUTATIONAL",
            "source_record_id": source_record_id,
        })


def read_orfs(path: Path) -> list[dict]:
    required = {"isoform_id", "orf_id", "orf_crosses_fusion_junction"}
    with open_text(path) as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        missing = required - set(reader.fieldnames or ())
        if missing:
            raise ValueError(f"Missing required ORF fields: {', '.join(sorted(missing))}")
        return [{key: clean(value) for key, value in row.items()} for row in reader]


def read_frame_calls(path: Path | None) -> dict[str, dict]:
    """Read strict parental-CDS frame calls keyed by final ORF identifier."""
    if path is None:
        return {}
    with open_text(path) as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        required = {"orf_id", "frame_class", "frame_reason"}
        missing = required - set(reader.fieldnames or ())
        if missing:
            raise ValueError(f"Missing frame-classification fields: {', '.join(sorted(missing))}")
        result = {}
        for row in reader:
            record = {key: clean(value) for key, value in row.items()}
            if record["orf_id"] in result:
                raise ValueError(f"Duplicate ORF frame call: {record['orf_id']}")
            result[record["orf_id"]] = record
        return result


def parse_pfam(path: Path, selected_orfs: dict[str, str]) -> list[tuple[str, dict]]:
    """Read HMMER domtblout and retain only final TransDecoder ORFs."""
    hits: list[tuple[str, dict]] = []
    with open_text(path) as handle:
        for line_number, raw in enumerate(handle, 1):
            if not raw.strip() or raw.startswith("#"):
                continue
            fields = raw.rstrip("\n").split(maxsplit=22)
            if len(fields) < 22:
                raise ValueError(f"Malformed Pfam domtblout at line {line_number}")
            orf_id = fields[3]
            isoform_id = selected_orfs.get(orf_id)
            if isoform_id is None:
                continue
            hits.append((isoform_id, {
                "orf_id": orf_id,
                "pfam_name": fields[0],
                "pfam_accession": fields[1],
                "hmm_length_aa": fields[2],
                "protein_length_aa": fields[5],
                "full_sequence_evalue": fields[6],
                "full_sequence_score": fields[7],
                "domain_number": fields[9],
                "domain_of": fields[10],
                "conditional_evalue": fields[11],
                "independent_evalue": fields[12],
                "domain_score": fields[13],
                "hmm_start_aa": fields[15],
                "hmm_end_aa": fields[16],
                "protein_start_aa": fields[17],
                "protein_end_aa": fields[18],
                "envelope_start_aa": fields[19],
                "envelope_end_aa": fields[20],
                "alignment_accuracy": fields[21],
                "description": fields[22] if len(fields) > 22 else "",
            }))
    return hits


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--orf-annotation", required=True, type=Path)
    parser.add_argument("--pfam-domtblout", required=True, type=Path)
    parser.add_argument("--frame-classification", type=Path,
                        help="Strict parental-CDS frame calls from classify_fusion_frame.py")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    if not args.orf_annotation.is_file() or not args.pfam_domtblout.is_file():
        raise FileNotFoundError("ORF annotation or Pfam domtblout file is missing")

    orfs = read_orfs(args.orf_annotation)
    frame_calls = read_frame_calls(args.frame_classification)
    seen_orf_ids: set[str] = set()
    selected_orfs: dict[str, str] = {}
    output_rows: list[dict] = []
    status_counts = Counter()
    for row in orfs:
        isoform_id, orf_id = row["isoform_id"], row["orf_id"]
        if not isoform_id or not orf_id:
            raise ValueError("Encountered an empty isoform_id or orf_id")
        if orf_id in seen_orf_ids:
            raise ValueError(f"Duplicate predicted ORF identifier: {orf_id}")
        seen_orf_ids.add(orf_id)
        selected_orfs[orf_id] = isoform_id
        crosses = row.get("orf_crosses_fusion_junction", "").upper() == "TRUE"
        status_counts["junction_crossing" if crosses else "noncrossing"] += 1
        prediction = {
            key: row.get(key, "") for key in (
                "orf_id", "cds_start_1based", "cds_end_1based", "cds_length_nt",
                "orf_type", "protein_length_aa", "transdecoder_score",
                "junction_offset_0based_boundary", "junction_phase", "nmd_status",
                "nmd_reason", "swissprot_hit", "swissprot_pident",
                "swissprot_alignment_length", "swissprot_evalue", "swissprot_bitscore",
            )
        }
        frame = frame_calls.get(orf_id)
        if frame:
            prediction["parental_cds_frame_class"] = frame["frame_class"]
            prediction["parental_cds_frame_reason"] = frame["frame_reason"]
        prediction["orf_crosses_fusion_junction"] = crosses
        add(output_rows, isoform_id, "orf_prediction", as_json(prediction), orf_id)
        add(output_rows, isoform_id, "orf_crosses_fusion_junction", str(crosses).upper(), orf_id)
        add(output_rows, isoform_id, "orf_nmd_status", row.get("nmd_status", ""), orf_id)
        if row.get("junction_phase", ""):
            add(output_rows, isoform_id, "orf_junction_phase", row["junction_phase"], orf_id)
        if frame:
            add(output_rows, isoform_id, "orf_parental_cds_frame", as_json({
                key: frame.get(key, "") for key in (
                    "frame_class", "frame_reason", "left_transcript_id", "right_transcript_id",
                    "left_cds_phase_after", "right_cds_phase_before",
                )
            }), orf_id)
        if row.get("swissprot_hit", ""):
            add(output_rows, isoform_id, "orf_swissprot_hit", as_json({
                "accession": row["swissprot_hit"],
                "percent_identity": row.get("swissprot_pident", ""),
                "alignment_length_aa": row.get("swissprot_alignment_length", ""),
                "evalue": row.get("swissprot_evalue", ""),
                "bitscore": row.get("swissprot_bitscore", ""),
            }), orf_id)
        # This allows the database to distinguish "no detected domain" from
        # "Pfam was never imported", without interpreting it biologically.
        add(output_rows, isoform_id, "domain_scan_status", "PFAM_SCANNED", orf_id)

    pfam_hits = parse_pfam(args.pfam_domtblout, selected_orfs)
    for index, (isoform_id, hit) in enumerate(pfam_hits, 1):
        source_record_id = f"{hit['orf_id']}:{hit['pfam_accession']}:{hit['domain_number']}:{index}"
        add(output_rows, isoform_id, "domain_pfam", as_json(hit), source_record_id)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    fields = ["entity_type", "entity_id", "annotation_type", "annotation_value",
              "evidence_level", "source_record_id"]
    with args.output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(output_rows)
    print(json.dumps({
        "predicted_orfs": len(orfs),
        "junction_crossing_orfs": status_counts["junction_crossing"],
        "noncrossing_orfs": status_counts["noncrossing"],
        "pfam_domains_on_final_orfs": len(pfam_hits),
        "database_annotation_rows": len(output_rows),
        "output": str(args.output),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
