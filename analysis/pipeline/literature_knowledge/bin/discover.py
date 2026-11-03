#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import read_jsonl, request, stable_id, url_with_query, utc_now, validate_contact_email, write_jsonl

EPMC_SEARCH = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
CROSSREF_WORK = "https://api.crossref.org/works/{doi}"


def epmc_article(item: dict) -> dict:
    doi = str(item.get("doi") or "").lower().strip()
    pmcid = str(item.get("pmcid") or "").upper().strip()
    source_id = f"doi:{doi}" if doi else (f"pmcid:{pmcid}" if pmcid else f"{item.get('source','MED')}:{item.get('id','')}")
    return {
        "article_id": stable_id("article", source_id), "source_id": source_id,
        "doi": doi or None, "pmid": item.get("pmid"), "pmcid": pmcid or None,
        "title": item.get("title") or "", "abstract": item.get("abstractText") or "",
        "authors": item.get("authorString") or "", "journal": item.get("journalTitle") or "",
        "publication_date": item.get("firstPublicationDate") or item.get("journalInfo", {}).get("printPublicationDate"),
        "is_open_access": str(item.get("isOpenAccess", "N")).upper() == "Y",
        "license": item.get("license"), "cited_by_count": item.get("citedByCount"),
        "discovery_source": "Europe PMC", "record_url": f"https://europepmc.org/article/{item.get('source','MED')}/{item.get('id','')}",
    }


def enrich_crossref(article: dict, email: str) -> dict:
    if not article.get("doi"):
        return article
    try:
        url = CROSSREF_WORK.format(doi=article["doi"])
        if email:
            url = url_with_query(url, mailto=email)
        body, _ = request(url, email)
        msg = json.loads(body)["message"]
        article["crossref_publisher"] = msg.get("publisher")
        article["crossref_type"] = msg.get("type")
        article["crossref_license_urls"] = [x.get("URL") for x in msg.get("license", []) if x.get("URL")]
        article["crossref_references_count"] = msg.get("references-count")
    except Exception as exc:
        article["crossref_error"] = f"{type(exc).__name__}: {exc}"
    return article


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--query", required=True); ap.add_argument("--max-results", type=int, default=100)
    ap.add_argument("--email", default=""); ap.add_argument("--fixture-dir", type=Path)
    ap.add_argument("--articles", type=Path, required=True); ap.add_argument("--events", type=Path, required=True)
    args = ap.parse_args()
    validate_contact_email(args.email)
    started = utc_now()
    if args.fixture_dir:
        articles = read_jsonl(args.fixture_dir / "articles.jsonl")[:args.max_results]
        source_url = str(args.fixture_dir / "articles.jsonl")
    else:
        url = url_with_query(EPMC_SEARCH, query=args.query, format="json", resultType="core", pageSize=min(args.max_results, 1000))
        body, _ = request(url, args.email)
        articles = [epmc_article(x) for x in json.loads(body).get("resultList", {}).get("result", [])]
        articles = [enrich_crossref(x, args.email) for x in articles[:args.max_results]]
        source_url = url
    write_jsonl(args.articles, articles)
    # Fail the discovery task itself if a network filesystem produced a partial
    # file, rather than allowing a downstream task to fail with less context.
    written_articles = read_jsonl(args.articles)
    if len(written_articles) != len(articles):
        raise RuntimeError(f"Article output verification failed: expected {len(articles)}, read {len(written_articles)}")
    write_jsonl(args.events, [{"activity_id": stable_id("activity", "discover", started, args.query),
        "activity_type": "literature_discovery", "started_at": started, "ended_at": utc_now(),
        "agent": "discover.py/0.1", "query": args.query, "source_url": source_url,
        "record_count": len(articles)}])
    print(f"Discovered {len(articles)} articles")
    return 0


if __name__ == "__main__": raise SystemExit(main())
