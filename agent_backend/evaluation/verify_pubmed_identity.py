#!/usr/bin/env python3
"""Verify candidate PMID/title/DOI identity against PubMed.

This is a provenance gate, not a biological inference tool.  It reads a
candidate JSONL pack, obtains the bibliographic title and DOI for each PMID
from PubMed E-utilities, and writes an auditable report.  ``--apply-neo4j`` is
deliberately narrow: it updates only an Article DOI when the PMID title agrees
with the graph title and PubMed supplies a different, non-empty DOI.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable


PUBMED_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"


def normalize_doi(value: Any) -> str:
    return re.sub(r"^https?://(?:dx\.)?doi\.org/", "", str(value or "").strip(), flags=re.I).lower()


def title_tokens(value: Any) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", str(value or "").lower()))


def title_agrees(left: Any, right: Any) -> bool:
    """Require a high token overlap; short or missing titles never pass."""
    a, b = title_tokens(left), title_tokens(right)
    return bool(a and b) and len(a & b) / max(len(a), len(b)) >= 0.85


def fetch_pubmed_metadata(pmid: str, email: str, timeout: int = 30) -> dict[str, str | None]:
    params = urllib.parse.urlencode({"db": "pubmed", "id": pmid, "retmode": "xml", "email": email, "tool": "fusion_longread_atlas"})
    request = urllib.request.Request(f"{PUBMED_URL}?{params}", headers={"User-Agent": "fusion-longread-atlas/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        root = ET.fromstring(response.read())
    article = root.find(".//PubmedArticle")
    if article is None:
        raise ValueError(f"PMID {pmid} was not returned by PubMed")
    # ArticleTitle frequently contains italic/sup/sub XML child nodes.  Using
    # ``findtext`` silently drops their tails and truncates otherwise identical
    # titles, so collect all text fragments before normalising whitespace.
    title_node = article.find(".//ArticleTitle")
    title = " ".join("".join(title_node.itertext()).split()) if title_node is not None else ""
    doi = None
    for node in article.findall(".//ArticleId"):
        if str(node.attrib.get("IdType", "")).lower() == "doi":
            doi = "".join(node.itertext()).strip() or None
            break
    return {"pmid": pmid, "title": title or None, "doi": doi}


def verify_candidate(candidate: dict[str, Any], fetcher: Callable[[str], dict[str, str | None]]) -> dict[str, Any]:
    source = candidate.get("source") or {}
    pmid = str(source.get("pmid") or "").strip()
    graph_title, graph_doi = source.get("title"), source.get("doi")
    base = {"id": candidate.get("id"), "article_id": source.get("article_id"), "claim_id": source.get("claim_id"), "pmid": pmid or None, "graph_title": graph_title, "graph_doi": graph_doi}
    if not pmid:
        return {**base, "status": "PMID_MISSING", "eligible_for_primary_or_gold": False}
    try:
        pubmed = fetcher(pmid)
    except Exception as exc:  # preserve failure in audit, never silently admit it
        return {**base, "status": "PUBMED_LOOKUP_FAILED", "eligible_for_primary_or_gold": False, "error": str(exc)}
    if not title_agrees(graph_title, pubmed.get("title")):
        return {**base, "pubmed": pubmed, "status": "TITLE_MISMATCH", "eligible_for_primary_or_gold": False}
    graph_value, pubmed_value = normalize_doi(graph_doi), normalize_doi(pubmed.get("doi"))
    if graph_value and pubmed_value and graph_value != pubmed_value:
        return {**base, "pubmed": pubmed, "status": "DOI_MISMATCH_CORRECTABLE", "eligible_for_primary_or_gold": True, "corrected_doi": pubmed.get("doi")}
    if not graph_value and pubmed_value:
        return {**base, "pubmed": pubmed, "status": "DOI_MISSING_CORRECTABLE", "eligible_for_primary_or_gold": True, "corrected_doi": pubmed.get("doi")}
    if graph_value and not pubmed_value:
        return {**base, "pubmed": pubmed, "status": "PUBMED_DOI_UNAVAILABLE", "eligible_for_primary_or_gold": True}
    return {**base, "pubmed": pubmed, "status": "IDENTITY_CONFIRMED", "eligible_for_primary_or_gold": True}


def apply_doi_corrections(records: list[dict[str, Any]], uri: str, username: str, password: str, database: str) -> int:
    from neo4j import GraphDatabase
    corrections = [record for record in records if record.get("status") in {"DOI_MISMATCH_CORRECTABLE", "DOI_MISSING_CORRECTABLE"} and record.get("article_id") and record.get("corrected_doi")]
    driver = GraphDatabase.driver(uri, auth=(username, password))
    try:
        with driver.session(database=database) as session:
            for record in corrections:
                session.run("MATCH (a:Article {article_id:$article_id}) SET a.doi=$doi RETURN count(a) AS updated", article_id=record["article_id"], doi=record["corrected_doi"]).consume()
    finally:
        driver.close()
    return len(corrections)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidates", type=Path, required=True)
    parser.add_argument("--email", required=True, help="Contact email required by NCBI E-utilities")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--apply-neo4j", action="store_true")
    parser.add_argument("--neo4j-uri", default=os.environ.get("NEO4J_URI", "bolt://127.0.0.1:7687"))
    parser.add_argument("--neo4j-username", default=os.environ.get("NEO4J_USERNAME", "neo4j"))
    parser.add_argument("--neo4j-database", default=os.environ.get("NEO4J_DATABASE", "neo4j"))
    args = parser.parse_args()
    rows = [json.loads(line) for line in args.candidates.read_text(encoding="utf-8").splitlines() if line.strip()]
    records = []
    for index, candidate in enumerate(rows):
        records.append(verify_candidate(candidate, lambda pmid: fetch_pubmed_metadata(pmid, args.email)))
        if index < len(rows) - 1:
            time.sleep(0.34)  # comply with the unauthenticated E-utilities rate limit
    applied = 0
    if args.apply_neo4j:
        password = os.environ.get("NEO4J_PASSWORD")
        if not password:
            raise SystemExit("NEO4J_PASSWORD is required for --apply-neo4j")
        applied = apply_doi_corrections(records, args.neo4j_uri, args.neo4j_username, password, args.neo4j_database)
    report = {"generated_at": datetime.now(UTC).isoformat(), "source": str(args.candidates), "records": records, "summary": {}}
    for record in records:
        report["summary"][record["status"]] = report["summary"].get(record["status"], 0) + 1
    report["summary"]["doi_corrections_applied"] = applied
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
