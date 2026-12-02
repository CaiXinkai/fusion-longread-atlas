#!/usr/bin/env python3
"""Incremental PubMed discovery and relevance screening for fusion literature."""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import request, stable_id, url_with_query, utc_now, validate_contact_email, write_jsonl

ESEARCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
EFETCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
CROSSREF_WORKS = "https://api.crossref.org/works/"
TERMS = '''(cancer[Title/Abstract] OR tumor*[Title/Abstract] OR tumour*[Title/Abstract] OR neoplasm*[Title/Abstract])
AND
("fusion gene*"[Title/Abstract] OR "fusion RNA*"[Title/Abstract] OR "fusion transcript*"[Title/Abstract]
 OR "chimeric gene*"[Title/Abstract] OR "chimeric RNA*"[Title/Abstract] OR "chimeric transcript*"[Title/Abstract])'''
POSITIVE = ("fusion gene", "fusion rna", "fusion transcript", "fusion protein", "gene fusion", "chimeric rna", "chimeric gene", "chimeric protein", "oncogenic fusion")
ARTIFICIAL = ("fusion tag", "gfp fusion", "reporter fusion", "recombinant fusion protein", "fc fusion", "antibody fusion", "protein engineering")
SCOPE = ("cancer", "tumor", "tumour", "carcinoma", "leukemia", "leukaemia", "lymphoma", "sarcoma", "neoplasm", "oncogenic", "review", "sequencing", "detection", "diagnostic", "assay", "bioinformatics", "database")


def text(node: ET.Element | None) -> str:
    return "" if node is None else "".join(node.itertext()).strip()


def initialize(db: sqlite3.Connection) -> None:
    db.executescript("""
    CREATE TABLE IF NOT EXISTS daily_paper(
      pmid TEXT PRIMARY KEY, doi TEXT, title TEXT NOT NULL, abstract TEXT NOT NULL,
      journal TEXT, publication_date TEXT, publication_date_source TEXT, authors TEXT, edat_from TEXT NOT NULL,
      edat_to TEXT NOT NULL, retrieved_at TEXT NOT NULL, relevance_status TEXT NOT NULL,
      relevance_reason TEXT, summary_en TEXT, summary_zh TEXT, screening_provider TEXT,
      screening_model TEXT, screening_version TEXT NOT NULL, title_zh TEXT
    );
    CREATE TABLE IF NOT EXISTS daily_run(
      run_id TEXT PRIMARY KEY, started_at TEXT NOT NULL, ended_at TEXT,
      edat_from TEXT NOT NULL, edat_to TEXT NOT NULL, query TEXT NOT NULL,
      discovered_count INTEGER NOT NULL, relevant_count INTEGER NOT NULL,
      status TEXT NOT NULL
    );
    """)
    columns = {row[1] for row in db.execute("PRAGMA table_info(daily_paper)")}
    if "title_zh" not in columns:
        db.execute("ALTER TABLE daily_paper ADD COLUMN title_zh TEXT")
    if "publication_date_source" not in columns:
        db.execute("ALTER TABLE daily_paper ADD COLUMN publication_date_source TEXT")


def search_pmids(query: str, start: str, end: str, email: str, page_size: int, max_results: int) -> list[str]:
    term = f"({query}) AND ({start}[EDAT] : {end}[EDAT])"
    found: list[str] = []
    offset = 0
    while max_results <= 0 or len(found) < max_results:
        size = page_size if max_results <= 0 else min(page_size, max_results - len(found))
        url = url_with_query(ESEARCH, db="pubmed", term=term, retmode="json", retstart=offset,
                             retmax=size, sort="pub date", email=email)
        body, _ = request(url, email)
        result = json.loads(body)["esearchresult"]
        ids = [str(item) for item in result.get("idlist", [])]
        found.extend(ids)
        offset += len(ids)
        if not ids or offset >= int(result.get("count", 0)):
            break
    unique = list(dict.fromkeys(found))
    return unique if max_results <= 0 else unique[:max_results]


def publication_date_from_article(article: ET.Element | None) -> tuple[str | None, str | None]:
    """Prefer PubMed's article-level electronic publication date.

    JournalIssue/PubDate is often only a month or year and is the source of
    misleading first-of-month/year display dates.  ArticleDate is tied to the
    individual article and, when present, preserves its online publication day.
    """
    if article is None:
        return None, None

    def value(node: ET.Element | None) -> str:
        return "-".join(filter(None, (
            text(node.find("Year") if node is not None else None),
            text(node.find("Month") if node is not None else None),
            text(node.find("Day") if node is not None else None),
        ))) or text(node.find("MedlineDate") if node is not None else None)

    article_dates = article.findall("ArticleDate")
    # Electronic date is the publisher's online-publication date.  Retain a
    # non-electronic ArticleDate as a better fallback than issue-level metadata.
    ordered = sorted(
        article_dates,
        key=lambda node: 0 if node.attrib.get("DateType", "").lower() == "electronic" else 1,
    )
    for node in ordered:
        date_value = value(node)
        if date_value:
            kind = node.attrib.get("DateType", "unspecified").strip().lower() or "unspecified"
            return date_value, f"pubmed_article_date_{kind}"

    issue_date = article.find("Journal/JournalIssue/PubDate")
    date_value = value(issue_date)
    return (date_value, "pubmed_journal_issue") if date_value else (None, None)


def has_full_publication_date(value: str | None) -> bool:
    """Whether an ISO-like date contains a publication day, not merely a period."""
    return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(value or "").strip()))


def publication_date_from_crossref_message(message: dict) -> tuple[str | None, str | None]:
    """Return the most specific publisher-supplied Crossref publication date."""
    for field in ("published-online", "published", "published-print", "issued"):
        parts = ((message.get(field) or {}).get("date-parts") or [[]])[0]
        if len(parts) < 3:
            continue
        try:
            year, month, day = (int(parts[0]), int(parts[1]), int(parts[2]))
            candidate = date(year, month, day).isoformat()
        except (TypeError, ValueError):
            continue
        return candidate, "crossref_" + field.replace("-", "_")
    return None, None


def crossref_publication_date(doi: str, email: str) -> tuple[str | None, str | None]:
    """Look up a DOI in Crossref's free public metadata API."""
    url = CROSSREF_WORKS + urllib.parse.quote(doi.strip(), safe="")
    body, _ = request(url, email, accept="application/json")
    return publication_date_from_crossref_message(json.loads(body).get("message") or {})


def enrich_incomplete_dates_from_crossref(
    records: list[dict], email: str, delay_seconds: float = 0.1,
) -> list[dict]:
    """Fill incomplete PubMed dates from Crossref without replacing precise dates."""
    cache: dict[str, tuple[str | None, str | None]] = {}
    for record in records:
        if has_full_publication_date(record.get("publication_date")) or not record.get("doi"):
            continue
        doi = str(record["doi"]).lower()
        if doi not in cache:
            try:
                cache[doi] = crossref_publication_date(doi, email)
            except Exception:
                cache[doi] = (None, None)
            if delay_seconds > 0:
                time.sleep(delay_seconds)
        publication_date, source = cache[doi]
        if publication_date:
            record["publication_date"] = publication_date
            record["publication_date_source"] = source
    return records


def parse_records(body: str) -> list[dict]:
    records: list[dict] = []
    root = ET.fromstring(body)
    for item in root.findall(".//PubmedArticle"):
        citation = item.find("MedlineCitation")
        article = citation.find("Article") if citation is not None else None
        pmid = text(citation.find("PMID") if citation is not None else None)
        title = text(article.find("ArticleTitle") if article is not None else None)
        abstract = " ".join(text(node) for node in item.findall(".//Abstract/AbstractText") if text(node))
        doi = ""
        for identifier in item.findall(".//ArticleId"):
            if identifier.attrib.get("IdType") == "doi":
                doi = text(identifier).lower()
        authors = []
        for author in item.findall(".//Author"):
            name = " ".join(filter(None, (text(author.find("ForeName")), text(author.find("LastName")))))
            if name:
                authors.append(name)
        publication_date, publication_date_source = publication_date_from_article(article)
        records.append({
            "pmid": pmid, "doi": doi or None, "title": title, "abstract": abstract,
            "journal": text(article.find("Journal/Title") if article is not None else None),
            "publication_date": publication_date or None,
            "publication_date_source": publication_date_source,
            "authors": "; ".join(authors),
        })
    return records


def fetch_records(pmids: list[str], email: str, batch_size: int = 100) -> list[dict]:
    records: list[dict] = []
    for offset in range(0, len(pmids), batch_size):
        batch = pmids[offset:offset + batch_size]
        url = url_with_query(EFETCH, db="pubmed", id=",".join(batch), retmode="xml", email=email)
        body, _ = request(url, email, accept="application/xml")
        records.extend(parse_records(body))
    return records


def fetch_all_records(query: str, start: str, end: str, email: str, batch_size: int = 100) -> list[dict]:
    """Use the Entrez history server so PubMed's 9,999 UID display cap is not a corpus cap."""
    term = f"({query}) AND ({start}[EDAT] : {end}[EDAT])"
    search_url = url_with_query(
        ESEARCH, db="pubmed", term=term, retmode="json", retmax=0,
        usehistory="y", email=email,
    )
    body, _ = request(search_url, email)
    result = json.loads(body)["esearchresult"]
    count = int(result.get("count", 0))
    webenv, query_key = result.get("webenv"), result.get("querykey")
    if count and (not webenv or not query_key):
        raise RuntimeError("PubMed history token was not returned")
    records: list[dict] = []
    for offset in range(0, count, batch_size):
        url = url_with_query(
            EFETCH, db="pubmed", query_key=query_key, WebEnv=webenv,
            retstart=offset, retmax=min(batch_size, count - offset),
            retmode="xml", email=email,
        )
        batch_body, _ = request(url, email, accept="application/xml")
        records.extend(parse_records(batch_body))
    return records


def heuristic_screen(record: dict) -> dict:
    content = f"{record['title']} {record['abstract']}".lower()
    matched = [term for term in POSITIVE if term in content]
    excluded = [term for term in ARTIFICIAL if term in content]
    relevant = bool(matched) and any(term in content for term in SCOPE) and not (
        excluded and not any(term in content for term in ("cancer", "tumor", "tumour", "leukemia", "leukaemia", "sarcoma"))
    )
    return {
        "relevant": relevant,
        "reason": ("matched fusion-event terminology" if relevant else
                   "likely artificial/recombinant fusion" if excluded else
                   "outside cancer, review, or fusion-technology scope" if matched else
                   "no target fusion event in title/abstract"),
        "summary_en": record["abstract"][:700] if relevant else "", "summary_zh": "", "title_zh": "",
        "provider": "rules", "model": "fusion-relevance-v1",
    }


def model_screen(record: dict, provider: str) -> dict:
    if provider != "deepseek":
        return heuristic_screen(record)
    key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not key:
        raise RuntimeError("DEEPSEEK_API_KEY is required for --screen-provider deepseek")
    prompt = {
        "title": record["title"], "abstract": record["abstract"],
        "criteria": "Include naturally occurring fusion events studied in cancer, reviews centered on fusion events, and methods/technologies/databases for fusion detection or interpretation. Exclude artificial constructs, fusion tags, recombinant/antibody fusion proteins, and papers where fusion is only incidental background. Return JSON with relevant, reason, summary_en, summary_zh, title_zh. Translate the paper title faithfully into Chinese in title_zh when relevant. Summaries must describe the paper, not add outside facts.",
    }
    payload = json.dumps({
        "model": os.getenv("DEEPSEEK_MODEL", "deepseek-chat"),
        "response_format": {"type": "json_object"}, "temperature": 0,
        "messages": [{"role": "system", "content": "You screen PubMed records for a fusion-event knowledge graph."},
                     {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)}],
    }).encode()
    req = urllib.request.Request(
        os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/") + "/chat/completions",
        data=payload, method="POST", headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=float(os.getenv("DEEPSEEK_TIMEOUT", "180"))) as response:
        result = json.loads(response.read())
    screened = json.loads(result["choices"][0]["message"]["content"])
    return {"relevant": bool(screened.get("relevant")), "reason": str(screened.get("reason", "")),
            "summary_en": str(screened.get("summary_en", "")), "summary_zh": str(screened.get("summary_zh", "")),
            "title_zh": str(screened.get("title_zh", "")),
            "provider": "deepseek", "model": os.getenv("DEEPSEEK_MODEL", "deepseek-chat")}


def main() -> int:
    ap = argparse.ArgumentParser()
    yesterday = date.today() - timedelta(days=1)
    ap.add_argument("--date-from", default=yesterday.isoformat()); ap.add_argument("--date-to", default=date.today().isoformat())
    ap.add_argument("--query", default=TERMS); ap.add_argument("--email", required=True)
    ap.add_argument("--max-results", type=int, default=0, help="0 means fetch every PubMed result in the date window")
    ap.add_argument("--page-size", type=int, default=200)
    ap.add_argument("--screen-provider", choices=("rules", "deepseek"), default="rules")
    ap.add_argument("--database", type=Path, required=True); ap.add_argument("--articles", type=Path, required=True)
    ap.add_argument("--events", type=Path, required=True)
    args = ap.parse_args(); validate_contact_email(args.email)
    started = utc_now(); run_id = stable_id("daily-run", args.date_from, args.date_to, args.query, started)
    if args.max_results <= 0:
        records = fetch_all_records(args.query, args.date_from, args.date_to, args.email, args.page_size)
    else:
        pmids = search_pmids(args.query, args.date_from, args.date_to, args.email, args.page_size, args.max_results)
        records = fetch_records(pmids, args.email)
    records = enrich_incomplete_dates_from_crossref(records, args.email)
    args.database.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(args.database); initialize(db)
    # PubMed history pages can occasionally overlap while the remote result set
    # is changing.  Keep one screened record per stable article identifier so a
    # duplicate page entry cannot propagate through every downstream stage.
    records_by_id: dict[str, dict] = {}
    for record in records:
        record_key = record.get("pmid") or record.get("doi") or stable_id(
            "pubmed-record", record.get("title", ""), record.get("publication_date", "")
        )
        records_by_id[record_key] = record
    records = list(records_by_id.values())
    accepted_by_id: dict[str, dict] = {}
    for record in records:
        try:
            decision = model_screen(record, args.screen_provider)
            status = "RELEVANT" if decision["relevant"] else "EXCLUDED"
        except Exception as exc:
            decision = heuristic_screen(record); status = "SCREEN_ERROR_FALLBACK_" + ("RELEVANT" if decision["relevant"] else "EXCLUDED")
            decision["reason"] = f"{type(exc).__name__}: {exc}; {decision['reason']}"
        db.execute("""INSERT OR REPLACE INTO daily_paper (
            pmid,doi,title,abstract,journal,publication_date,publication_date_source,authors,edat_from,edat_to,retrieved_at,
            relevance_status,relevance_reason,summary_en,summary_zh,screening_provider,screening_model,
            screening_version,title_zh
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
            record["pmid"], record["doi"], record["title"], record["abstract"], record["journal"],
            record["publication_date"], record["publication_date_source"], record["authors"], args.date_from, args.date_to, utc_now(), status,
            decision["reason"], decision["summary_en"], decision["summary_zh"], decision["provider"],
            decision["model"], "fusion-daily-screen-v1", decision.get("title_zh", ""),
        ))
        if decision["relevant"]:
            source_id = f"doi:{record['doi']}" if record["doi"] else f"MED:{record['pmid']}"
            article = {
                "article_id": stable_id("article", source_id), "source_id": source_id,
                **record, "pmcid": None, "is_open_access": False, "license": None,
                "cited_by_count": None, "discovery_source": "PubMed daily update",
                "record_url": f"https://pubmed.ncbi.nlm.nih.gov/{record['pmid']}/",
                "screening": decision,
            }
            accepted_by_id[article["article_id"]] = article
    accepted = list(accepted_by_id.values())
    ended = utc_now()
    db.execute("INSERT INTO daily_run VALUES (?,?,?,?,?,?,?,?,?)",
               (run_id, started, ended, args.date_from, args.date_to, args.query, len(records), len(accepted), "COMPLETED"))
    db.commit(); db.close()
    write_jsonl(args.articles, accepted)
    write_jsonl(args.events, [{"activity_id": run_id, "activity_type": "daily_pubmed_discovery",
        "started_at": started, "ended_at": ended, "agent": "daily_updates.py/1.0", "query": args.query,
        "source_url": "https://pubmed.ncbi.nlm.nih.gov/", "record_count": len(accepted),
        "discovered_count": len(records), "date_from": args.date_from, "date_to": args.date_to}])
    print(f"PubMed discovered {len(records)}; retained {len(accepted)} relevant records")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
