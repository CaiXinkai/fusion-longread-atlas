#!/usr/bin/env python3
"""Convert HUMAN_ACCEPT claim rows into the core external-annotation format."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path


OUTPUT_FIELDS = [
    "entity_type", "entity_id", "annotation_type", "annotation_value",
    "evidence_level", "source_record_id",
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with args.input.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    accepted = []
    for row in rows:
        if str(row.get("review_status", "")).strip().upper() != "HUMAN_ACCEPT":
            continue
        if row.get("polarity") == "NEGATED" or row.get("certainty") == "UNCERTAIN":
            continue
        payload = {
            key: row.get(key, "") for key in (
                "claim_id", "predicate", "object_text", "polarity", "certainty", "discourse_role",
                "evidence_type", "cancer_type", "cell_line", "sample_context", "assay_method",
                "validation_method", "section_name", "passage_id", "evidence_sentence", "evidence_paragraph",
                "study_design", "model_system", "comparator", "outcome", "evidence_strength",
                "source_scope", "context_quality", "extractor_name",
                "extractor_version", "extractor_confidence", "review_status", "reviewer_comment",
                "doi", "pmid", "title", "license",
            )
        }
        accepted.append({
            "entity_type": "gene_pair",
            "entity_id": row["subject_id"].replace("--", "|"),
            "annotation_type": "LITERATURE_CLAIM",
            "annotation_value": json.dumps(payload, ensure_ascii=False, sort_keys=True),
            "evidence_level": "CURATED",
            "source_record_id": row.get("doi") or row.get("pmid") or row["article_id"],
        })
    with args.output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(accepted)
    print(f"Exported {len(accepted)} HUMAN_ACCEPT claims to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
