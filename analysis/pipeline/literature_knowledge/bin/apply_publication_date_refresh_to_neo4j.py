#!/usr/bin/env python3
"""Apply a PubMed publication-date refresh report to existing Neo4j Article nodes."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--neo4j-uri", default=os.getenv("NEO4J_URI", "bolt://127.0.0.1:7687"))
    parser.add_argument("--neo4j-username", default=os.getenv("NEO4J_USERNAME", "neo4j"))
    parser.add_argument("--neo4j-password", default=os.getenv("NEO4J_PASSWORD", ""))
    parser.add_argument("--neo4j-database", default=os.getenv("NEO4J_DATABASE", "neo4j"))
    args = parser.parse_args()
    if not args.neo4j_password:
        raise SystemExit("--neo4j-password or NEO4J_PASSWORD is required")
    try:
        from neo4j import GraphDatabase
    except ImportError as exc:
        raise SystemExit("Install requirements-rag.txt before updating Neo4j") from exc

    report = json.loads(args.report.read_text(encoding="utf-8"))
    rows = [
        {"canonical_id": f"pmid:{item['pmid']}", "pmid": str(item["pmid"]),
         "publication_date": item["publication_date"]}
        for item in report.get("updates", [])
        if item.get("pmid") and item.get("publication_date")
    ]
    if not rows:
        print("No corrected PMID dates to apply to Neo4j.")
        return 0
    driver = GraphDatabase.driver(args.neo4j_uri, auth=(args.neo4j_username, args.neo4j_password))
    try:
        with driver.session(database=args.neo4j_database) as session:
            result = session.run("""
                UNWIND $rows AS row
                MATCH (article:Article)
                WHERE article.canonical_id=row.canonical_id OR toString(article.pmid)=row.pmid
                SET article.publication_date=row.publication_date
                RETURN count(article) AS updated
            """, rows=rows).single()
            updated = int(result["updated"]) if result else 0
    finally:
        driver.close()
    print(json.dumps({"requested": len(rows), "updated_article_nodes": updated}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
