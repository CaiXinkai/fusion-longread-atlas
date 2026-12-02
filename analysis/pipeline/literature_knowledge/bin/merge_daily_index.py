#!/usr/bin/env python3
"""Merge one daily PubMed screening database into the persistent public index."""
from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

from daily_updates import initialize


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--database", type=Path, required=True)
    args = parser.parse_args()
    args.database.parent.mkdir(parents=True, exist_ok=True)
    target = sqlite3.connect(args.database)
    try:
        initialize(target)
        target.execute("ATTACH DATABASE ? AS incoming", (str(args.input.resolve()),))
        incoming_columns = {
            row[1] for row in target.execute("PRAGMA incoming.table_info(daily_paper)")
        }
        publication_date_source = (
            "publication_date_source" if "publication_date_source" in incoming_columns else "NULL"
        )
        with target:
            target.execute("""
                INSERT OR REPLACE INTO daily_paper (
                    pmid,doi,title,abstract,journal,publication_date,publication_date_source,authors,edat_from,edat_to,retrieved_at,
                    relevance_status,relevance_reason,summary_en,summary_zh,screening_provider,screening_model,
                    screening_version,title_zh
                )
                SELECT pmid,doi,title,abstract,journal,publication_date,""" + publication_date_source + """,authors,edat_from,edat_to,retrieved_at,
                       relevance_status,relevance_reason,summary_en,summary_zh,screening_provider,screening_model,
                       screening_version,title_zh
                FROM incoming.daily_paper
            """)
            target.execute("""
                INSERT OR REPLACE INTO daily_run
                SELECT * FROM incoming.daily_run
            """)
        papers = target.execute("SELECT COUNT(*) FROM daily_paper WHERE relevance_status LIKE '%RELEVANT'").fetchone()[0]
        runs = target.execute("SELECT COUNT(*) FROM daily_run").fetchone()[0]
    finally:
        target.close()
    print(f"Persistent daily index: {papers} relevant papers across {runs} runs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
