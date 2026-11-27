#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import shutil
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import read_jsonl, request, sha256_file, url_with_query, utc_now, validate_contact_email, write_jsonl

EPMC_XML = "https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML"
EPMC_SEARCH = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
UNPAYWALL = "https://api.unpaywall.org/v2/{doi}"


def safe_name(article_id: str, suffix: str) -> str:
    return article_id.replace(":", "_") + suffix


def resolve_epmc_open_access(article: dict, email: str) -> dict | None:
    """Resolve a PubMed-only record to licensed Europe PMC JATS metadata.

    The daily PubMed feed does not carry PMCID/OA flags.  Resolving only here
    (after relevance screening) keeps the public API usage bounded and lets
    downstream figure extraction operate on the authoritative JATS XML.
    """
    pmcid = str(article.get("pmcid") or "").upper().strip()
    license_name = article.get("license")
    is_open_access = bool(article.get("is_open_access"))
    if not pmcid and article.get("pmid"):
        query = f"EXT_ID:{article['pmid']}"
        body, _ = request(url_with_query(
            EPMC_SEARCH, query=query, format="json", resultType="core", pageSize=1
        ), email)
        records = json.loads(body).get("resultList", {}).get("result", [])
        if records:
            record = records[0]
            pmcid = str(record.get("pmcid") or "").upper().strip()
            is_open_access = str(record.get("isOpenAccess") or "N").upper() == "Y"
            license_name = record.get("license") or license_name
    if pmcid and is_open_access and license_name:
        return {"pmcid": pmcid, "license": license_name}
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--articles", type=Path, required=True); ap.add_argument("--email", default="")
    ap.add_argument("--fixture-dir", type=Path); ap.add_argument("--documents", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True); args = ap.parse_args()
    validate_contact_email(args.email)
    args.documents.mkdir(parents=True, exist_ok=True); rows = []
    for article in read_jsonl(args.articles):
        row = {"article_id": article["article_id"], "status": "metadata_abstract_only",
               "retrieved_at": utc_now(), "license": article.get("license"), "source_url": None,
               "local_path": None, "media_type": None, "sha256": None, "error": None}
        try:
            if args.fixture_dir:
                candidates = list(args.fixture_dir.glob(safe_name(article["article_id"], ".*")))
                candidates = [x for x in candidates if x.suffix.lower() in {".xml", ".pdf", ".txt"}]
                if candidates:
                    src = candidates[0]; dst = args.documents / src.name; shutil.copyfile(src, dst)
                    row.update(status="retrieved_fixture", source_url=str(src), local_path=dst.name,
                               media_type={".xml":"application/xml", ".pdf":"application/pdf"}.get(dst.suffix.lower(), "text/plain"),
                               sha256=sha256_file(dst))
            else:
                epmc = resolve_epmc_open_access(article, args.email)
                if epmc:
                    url = EPMC_XML.format(pmcid=urllib.parse.quote(epmc["pmcid"]))
                    body, _ = request(url, args.email, "application/xml")
                    dst = args.documents / safe_name(article["article_id"], ".xml"); dst.write_bytes(body)
                    row.update(status="retrieved_open_fulltext", source_url=url, local_path=dst.name,
                               media_type="application/xml", sha256=sha256_file(dst),
                               license=epmc["license"], pmcid=epmc["pmcid"])
                elif article.get("doi") and args.email:
                    url = UNPAYWALL.format(doi=urllib.parse.quote(article["doi"], safe="")) + "?email=" + urllib.parse.quote(args.email)
                    body, _ = request(url, args.email); data = __import__("json").loads(body)
                    loc = data.get("best_oa_location") or {}; pdf_url = loc.get("url_for_pdf")
                    row["license"] = loc.get("license") or row["license"]; row["source_url"] = pdf_url or loc.get("url")
                    if pdf_url and row["license"]:
                        pdf, _ = request(pdf_url, args.email, "application/pdf")
                        if not pdf.startswith(b"%PDF"):
                            raise ValueError("OA location did not return a PDF")
                        dst = args.documents / safe_name(article["article_id"], ".pdf"); dst.write_bytes(pdf)
                        row.update(status="retrieved_open_fulltext", local_path=dst.name,
                                   media_type="application/pdf", sha256=sha256_file(dst))
                    else:
                        row["status"] = "oa_location_without_licensed_pdf"
        except Exception as exc:
            row["status"] = "retrieval_failed"; row["error"] = f"{type(exc).__name__}: {exc}"
        rows.append(row)
    write_jsonl(args.manifest, rows); print(f"Acquisition manifest: {len(rows)} records")
    return 0


if __name__ == "__main__": raise SystemExit(main())
