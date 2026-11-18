"""Canonical, paper-level metrics for the daily literature corpus."""
from __future__ import annotations

from collections import Counter
from datetime import date
from pathlib import Path
import re
import sqlite3
from typing import Any

METRIC_CONTRACT_VERSION = "daily-literature-corpus-v2"
_DATE = re.compile(r"^(?P<year>\d{4})(?:[-/\s](?P<month>\d{1,2}|[A-Za-z]{3,9})(?:[-/\s](?P<day>\d{1,2}))?)?$")
_MONTHS = {"jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12}


def normalize_publication_date(value: Any) -> str | None:
    """Return a valid ISO date, placing valid partial dates at their first day."""
    match = _DATE.fullmatch(str(value or "").strip())
    if not match:
        return None
    year = int(match.group("year"))
    raw_month = match.group("month")
    month = 1 if raw_month is None else (int(raw_month) if raw_month.isdigit() else _MONTHS.get(raw_month.lower(), 0))
    day = int(match.group("day") or 1)
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def paper_identity(pmid: Any, doi: Any) -> str | None:
    """DOI is preferred; PMID is a deterministic fallback when DOI is absent."""
    normalized_doi = str(doi or "").strip().lower()
    if normalized_doi:
        return f"doi:{normalized_doi}"
    normalized_pmid = str(pmid or "").strip()
    return f"pmid:{normalized_pmid}" if normalized_pmid else None


def corpus_metrics(database: str | Path, *, date_from: str | None = None, date_to: str | None = None, as_of: date | None = None) -> dict[str, Any]:
    """Build every public corpus count from one canonical paper-level collection.

    Relevant source rows are first grouped by DOI/PMID.  Each paper then gets the
    earliest valid normalized publication date among its relevant source rows.  Date
    filtering and year aggregation operate only on those canonical paper records.
    """
    start = date.fromisoformat(date_from) if date_from else None
    end = date.fromisoformat(date_to) if date_to else None
    if start and end and start > end:
        raise ValueError("date_from must not be later than date_to")
    path = Path(database).expanduser()
    uri = f"file:{path.resolve().as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True, timeout=2.0) as connection:
        rows = connection.execute(
            "SELECT pmid, doi, publication_date FROM daily_paper WHERE relevance_status LIKE '%RELEVANT'"
        ).fetchall()

    grouped: dict[str, list[str | None]] = {}
    unidentified_records = 0
    for pmid, doi, publication_date in rows:
        identity = paper_identity(pmid, doi)
        if identity is None:
            unidentified_records += 1
            continue
        grouped.setdefault(identity, []).append(normalize_publication_date(publication_date))

    canonical: list[dict[str, Any]] = []
    conflicting = 0
    without_date = 0
    for identity, dates in grouped.items():
        valid_dates = sorted({item for item in dates if item is not None})
        if len(valid_dates) > 1:
            conflicting += 1
        canonical_date = valid_dates[0] if valid_dates else None
        if canonical_date is None:
            without_date += 1
        canonical.append({"identity": identity, "publication_date": canonical_date, "source_record_count": len(dates)})

    selected = [
        item for item in canonical
        if item["publication_date"] is not None
        and (start is None or item["publication_date"] >= start.isoformat())
        and (end is None or item["publication_date"] <= end.isoformat())
    ]
    annual = Counter(int(item["publication_date"][:4]) for item in selected)
    today = as_of or date.today()
    future = sum(date.fromisoformat(item["publication_date"]) > today for item in selected)
    return {
        "metric_contract_version": METRIC_CONTRACT_VERSION,
        "identity_rule": "normalized DOI when present; otherwise PubMed ID",
        "canonical_publication_date_rule": "earliest valid normalized publication date among relevant duplicate records",
        "unique_paper_count": len(selected) if (start or end) else len(canonical),
        "relevant_record_count": sum(item["source_record_count"] for item in selected) if (start or end) else len(rows),
        "publication_date_scope": {"field": "publication_date", "date_from": date_from, "date_to": date_to, "inclusive": True},
        "publication_year_counts": [{"year": year, "paper_count": annual[year], "is_future": year > today.year} for year in sorted(annual)],
        "quality": {
            "papers_without_valid_publication_date": without_date,
            "papers_with_conflicting_publication_dates": conflicting,
            "unidentified_relevant_record_count": unidentified_records,
            "future_dated_paper_count": future,
            "as_of": today.isoformat(),
        },
    }
