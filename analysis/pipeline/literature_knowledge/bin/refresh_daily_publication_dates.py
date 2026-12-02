#!/usr/bin/env python3
"""Correct PubMed dates in the persistent daily literature index.

This is deliberately metadata-only: it re-fetches PubMed XML by PMID and does
not re-screen papers, call an LLM, or re-run the historical workflow.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import time
from datetime import date
from pathlib import Path

from daily_updates import (
    crossref_publication_date,
    fetch_records,
    has_full_publication_date,
    initialize,
)
from common import utc_now, validate_contact_email


PARTIAL_DATE = re.compile(r"^\d{4}(?:-(?:\d{1,2}|[A-Za-z]{3}))?$")


def needs_refresh(value: str | None, today: date) -> bool:
    """Identify dates that were likely synthesized from incomplete issue data."""
    if not value:
        return True
    value = value.strip()
    if PARTIAL_DATE.fullmatch(value):
        return True
    try:
        return date.fromisoformat(value) > today
    except ValueError:
        return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--email", help="NCBI contact email; required unless rebuilding a report only")
    parser.add_argument("--batch-size", type=int, default=100)
    parser.add_argument(
        "--only-incomplete-or-future", action="store_true",
        help="only repair year/month-only, missing, malformed, or future dates",
    )
    parser.add_argument("--limit", type=int, default=0, help="0 means no limit")
    parser.add_argument(
        "--crossref-fallback", action="store_true",
        help="for incomplete PubMed dates, use the free Crossref DOI publication-date metadata",
    )
    parser.add_argument("--crossref-delay-seconds", type=float, default=0.1)
    parser.add_argument(
        "--report-current-article-dates", action="store_true",
        help="rebuild a Neo4j sync report from already stored ArticleDate values without network access",
    )
    parser.add_argument("--report", type=Path, help="write an audit JSON report")
    args = parser.parse_args()
    if args.crossref_fallback and args.report_current_article_dates:
        parser.error("--crossref-fallback and --report-current-article-dates cannot be combined")
    if not args.report_current_article_dates and not args.email:
        parser.error("--email is required unless --report-current-article-dates is used")
    if args.email:
        validate_contact_email(args.email)

    db = sqlite3.connect(args.database)
    try:
        initialize(db)
        if args.report_current_article_dates:
            saved_rows = db.execute("""
                SELECT pmid, doi, title, publication_date, publication_date_source
                FROM daily_paper
                WHERE pmid IS NOT NULL AND relevance_status LIKE '%RELEVANT'
                  AND publication_date IS NOT NULL
                  AND publication_date_source LIKE 'pubmed_article_date_%'
                ORDER BY pmid
            """).fetchall()
            changed = [{
                "pmid": pmid, "old_publication_date": None,
                "publication_date": publication_date, "publication_date_source": source,
                "title": title, "doi": doi,
            } for pmid, doi, title, publication_date, source in saved_rows]
            existing: dict[str, str | None] = {}
            fetched: dict[str, dict] = {}
            skipped = 0
        elif args.crossref_fallback:
            rows = db.execute(
                "SELECT pmid, doi, title, publication_date, publication_date_source FROM daily_paper "
                "WHERE pmid IS NOT NULL AND relevance_status LIKE '%RELEVANT' ORDER BY pmid"
            ).fetchall()
            rows = [row for row in rows if row[1] and (
                not has_full_publication_date(row[3])
                or not str(row[4] or "").startswith(("pubmed_article_date_", "crossref_"))
            )]
            if args.limit > 0:
                rows = rows[:args.limit]
            existing = {pmid: publication_date for pmid, _, _, publication_date, _ in rows}
            fetched = {}
            changed = []
            skipped = 0
            cache: dict[str, tuple[str | None, str | None]] = {}
            with db:
                for pmid, doi, title, old_date, _ in rows:
                    if not doi:
                        skipped += 1
                        continue
                    if doi not in cache:
                        try:
                            cache[doi] = crossref_publication_date(doi, args.email)
                        except Exception:
                            cache[doi] = (None, None)
                        if args.crossref_delay_seconds > 0:
                            time.sleep(args.crossref_delay_seconds)
                    new_date, source = cache[doi]
                    if not new_date:
                        skipped += 1
                        continue
                    if new_date == old_date:
                        continue
                    db.execute(
                        "UPDATE daily_paper SET publication_date=?, publication_date_source=?, retrieved_at=? "
                        "WHERE pmid=?",
                        (new_date, source, utc_now(), pmid),
                    )
                    changed.append({
                        "pmid": pmid, "old_publication_date": old_date,
                        "publication_date": new_date, "publication_date_source": source,
                        "title": title, "doi": doi,
                    })
        else:
            rows = db.execute(
                "SELECT pmid, publication_date FROM daily_paper "
                "WHERE pmid IS NOT NULL AND relevance_status LIKE '%RELEVANT' ORDER BY pmid"
            ).fetchall()
            if args.only_incomplete_or_future:
                today = date.today()
                rows = [row for row in rows if needs_refresh(row[1], today)]
            if args.limit > 0:
                rows = rows[:args.limit]
            existing = {pmid: publication_date for pmid, publication_date in rows}
            records = fetch_records(list(existing), args.email, args.batch_size) if existing else []
            fetched = {record["pmid"]: record for record in records}
            changed = []
            skipped = 0
            with db:
                for pmid, old_date in existing.items():
                    record = fetched.get(pmid)
                    new_date = record.get("publication_date") if record else None
                    if not new_date:
                        skipped += 1
                        continue
                    source = record.get("publication_date_source")
                    if new_date == old_date:
                        continue
                    db.execute(
                        "UPDATE daily_paper SET publication_date=?, publication_date_source=?, retrieved_at=? "
                        "WHERE pmid=?",
                        (new_date, source, utc_now(), pmid),
                    )
                    changed.append({
                        "pmid": pmid, "old_publication_date": old_date,
                        "publication_date": new_date, "publication_date_source": source,
                        "title": record.get("title"), "doi": record.get("doi"),
                    })
    finally:
        db.close()

    report = {
        "selected": len(changed) if args.report_current_article_dates else len(existing),
        "fetched": len(fetched), "updated": len(changed),
        "unchanged": 0 if args.report_current_article_dates else len(existing) - len(changed) - skipped,
        "missing_or_undated": skipped,
        "updates": changed,
    }
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "updates"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
