#!/usr/bin/env python3
"""Backfill missing Chinese PubMed titles in the persistent daily index."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import time
import urllib.request
from pathlib import Path

from daily_updates import initialize


def translate_batch(rows: list[sqlite3.Row]) -> dict[str, str]:
    key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not key:
        raise RuntimeError("DEEPSEEK_API_KEY is required")
    records = [{"pmid": row["pmid"], "title": row["title"]} for row in rows]
    payload = json.dumps({
        "model": os.getenv("DEEPSEEK_MODEL", "deepseek-chat"),
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": (
                "Translate biomedical paper titles faithfully into concise academic Chinese. "
                "Keep gene symbols, drug names and technical abbreviations unchanged. "
                "Return one JSON object whose translations field maps each PMID to its Chinese title."
            )},
            {"role": "user", "content": json.dumps(records, ensure_ascii=False)},
        ],
    }, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/") + "/chat/completions",
        data=payload,
        method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=float(os.getenv("DEEPSEEK_TIMEOUT", "180"))) as response:
        result = json.loads(response.read())
    content = json.loads(result["choices"][0]["message"]["content"])
    return {str(key): str(value).strip() for key, value in content.get("translations", {}).items() if str(value).strip()}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--batch-size", type=int, default=20)
    parser.add_argument("--limit", type=int, default=0, help="0 updates every missing relevant title")
    parser.add_argument("--sleep", type=float, default=0.5)
    args = parser.parse_args()

    database = sqlite3.connect(args.database)
    database.row_factory = sqlite3.Row
    initialize(database)
    sql = """
        SELECT pmid, title
        FROM daily_paper
        WHERE relevance_status LIKE '%RELEVANT'
          AND COALESCE(title_zh, '') = ''
        ORDER BY COALESCE(publication_date, retrieved_at) DESC, pmid DESC
    """
    parameters: tuple[int, ...] = ()
    if args.limit > 0:
        sql += " LIMIT ?"
        parameters = (args.limit,)
    rows = database.execute(sql, parameters).fetchall()
    updated = 0
    for offset in range(0, len(rows), max(1, args.batch_size)):
        batch = rows[offset:offset + max(1, args.batch_size)]
        translations = translate_batch(batch)
        with database:
            for pmid, title_zh in translations.items():
                database.execute("UPDATE daily_paper SET title_zh=? WHERE pmid=?", (title_zh, pmid))
                updated += 1
        print(f"Translated {updated}/{len(rows)} missing titles", flush=True)
        if offset + len(batch) < len(rows):
            time.sleep(max(0, args.sleep))
    database.close()
    print(f"Completed: {updated} Chinese titles added")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

