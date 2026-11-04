#!/usr/bin/env python3
"""Export claim candidates as a stable TSV for human review."""
from __future__ import annotations

import argparse
import csv
import sqlite3
from pathlib import Path


FIELDS = [
    "claim_id", "article_id", "subject_type", "subject_id", "predicate", "object_text",
    "polarity", "certainty", "discourse_role", "evidence_type", "cancer_type", "cell_line",
    "sample_context", "assay_method", "validation_method", "section_name", "passage_id",
    "evidence_sentence", "evidence_paragraph", "study_design", "model_system", "comparator",
    "outcome", "evidence_strength", "source_scope", "context_quality",
    "extractor_name", "extractor_version", "extractor_confidence", "review_status", "reviewer_comment",
    "doi", "pmid", "title", "license",
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    connection = sqlite3.connect(f"file:{args.database.as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    rows = connection.execute(
        "SELECT c.*,a.doi,a.pmid,a.title,a.license FROM literature_claim c "
        "JOIN article a ON a.article_id=c.article_id ORDER BY c.article_id,c.claim_id"
    ).fetchall()
    connection.close()
    with args.output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row[field] if field in row.keys() else "" for field in FIELDS})
    print(f"Exported {len(rows)} claim candidates to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
