#!/usr/bin/env python3
"""Fail-closed PubMed identity gate for the daily literature intake.

Only an article whose PubMed PMID resolves to a sufficiently matching title is
allowed into the downstream acquisition/extraction path.  A PubMed DOI replaces
a missing or inconsistent discovered DOI, while every rejected row is retained
in the audit JSONL with its reason.  This prevents malformed bibliographic
metadata from becoming a source citation for graph claims.
"""
from __future__ import annotations

import argparse
import json
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


PUBMED_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"


def normalized_doi(value: Any) -> str:
    return re.sub(r"^https?://(?:dx\.)?doi\.org/", "", str(value or "").strip(), flags=re.I).lower()


def tokens(value: Any) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", str(value or "").lower()))


def matching_title(discovered: Any, pubmed: Any) -> bool:
    left, right = tokens(discovered), tokens(pubmed)
    return bool(left and right) and len(left & right) / max(len(left), len(right)) >= 0.85


def fetch_pubmed(pmid: str, email: str, timeout: int) -> dict[str, str | None]:
    query = urllib.parse.urlencode({"db": "pubmed", "id": pmid, "retmode": "xml", "email": email, "tool": "fusion_longread_atlas"})
    request = urllib.request.Request(f"{PUBMED_URL}?{query}", headers={"User-Agent": "fusion-longread-atlas/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        root = ET.fromstring(response.read())
    article = root.find(".//PubmedArticle")
    if article is None:
        raise ValueError("PMID_NOT_RETURNED")
    title_node = article.find(".//ArticleTitle")
    title = " ".join("".join(title_node.itertext()).split()) if title_node is not None else ""
    doi = next(("".join(node.itertext()).strip() for node in article.findall(".//ArticleId") if node.attrib.get("IdType", "").lower() == "doi"), None)
    return {"title": title or None, "doi": doi or None}


def assess(article: dict[str, Any], pubmed: dict[str, str | None] | None, error: str | None = None) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    base = {"article_id": article.get("article_id"), "pmid": article.get("pmid"), "discovered_title": article.get("title"), "discovered_doi": article.get("doi"), "checked_at": datetime.now(UTC).isoformat()}
    if error:
        return None, {**base, "decision": "QUARANTINED", "reason": "PUBMED_LOOKUP_FAILED", "error": error}
    if not matching_title(article.get("title"), (pubmed or {}).get("title")):
        return None, {**base, "pubmed": pubmed, "decision": "QUARANTINED", "reason": "TITLE_MISMATCH"}
    admitted = {**article, "doi": (pubmed or {}).get("doi") or article.get("doi"), "identity_status": "PUBMED_TITLE_VERIFIED", "identity_checked_at": base["checked_at"], "identity_source": "pubmed"}
    corrected = normalized_doi(article.get("doi")) != normalized_doi(admitted.get("doi"))
    return admitted, {**base, "pubmed": pubmed, "decision": "ADMITTED", "reason": "DOI_CORRECTED" if corrected else "IDENTITY_CONFIRMED", "corrected_doi": admitted.get("doi") if corrected else None}


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--articles", type=Path, required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--audit-output", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=30)
    args = parser.parse_args()
    incoming = [json.loads(line) for line in args.articles.read_text(encoding="utf-8").splitlines() if line.strip()]
    accepted, audit = [], []
    for index, article in enumerate(incoming):
        pmid = str(article.get("pmid") or "").strip()
        if not pmid:
            admitted, record = assess(article, None, "PMID_MISSING")
        else:
            try:
                admitted, record = assess(article, fetch_pubmed(pmid, args.email, args.timeout))
            except Exception as exc:
                admitted, record = assess(article, None, str(exc))
        audit.append(record)
        if admitted:
            accepted.append(admitted)
        if index < len(incoming) - 1:
            time.sleep(0.34)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.audit_output.parent.mkdir(parents=True, exist_ok=True)
    write_jsonl(args.output, accepted)
    write_jsonl(args.audit_output, audit)
    print(json.dumps({"input": len(incoming), "admitted": len(accepted), "quarantined": len(incoming) - len(accepted)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
