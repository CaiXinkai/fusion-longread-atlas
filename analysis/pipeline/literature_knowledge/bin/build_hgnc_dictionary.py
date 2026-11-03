#!/usr/bin/env python3
"""Download/convert a versioned HGNC complete set into the extractor schema."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_URL = "https://storage.googleapis.com/public-download-files/hgnc/tsv/tsv/hgnc_complete_set.txt"


def split_aliases(value: str) -> list[str]:
    return [x.strip().strip('"') for x in re.split(r"[|,]", value or "") if x.strip().strip('"')]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--raw", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--metadata", type=Path, required=True)
    args = ap.parse_args()
    args.raw.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(args.url, headers={"User-Agent": "fusion-literature-knowledge/0.2"})
    with urllib.request.urlopen(request, timeout=300) as response:
        args.raw.write_bytes(response.read())
    rows = []
    with args.raw.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            if row.get("status", "Approved") != "Approved" or not row.get("symbol"):
                continue
            aliases = split_aliases(row.get("alias_symbol", "")) + split_aliases(row.get("prev_symbol", ""))
            aliases = sorted({x for x in aliases if x and x != row["symbol"]})
            rows.append({"symbol": row["symbol"], "standard_id": row.get("hgnc_id", ""),
                         "gene_type": row.get("locus_type", "unknown"), "aliases": "|".join(aliases)})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["symbol", "standard_id", "gene_type", "aliases"],
                                delimiter="\t", lineterminator="\n")
        writer.writeheader(); writer.writerows(rows)
    metadata = {"source": "HGNC complete approved dataset", "source_url": args.url,
                "license": "CC0", "retrieved_at": datetime.now(timezone.utc).isoformat(),
                "raw_sha256": sha256(args.raw), "dictionary_sha256": sha256(args.output),
                "approved_gene_count": len(rows)}
    args.metadata.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    print(json.dumps(metadata, indent=2)); return 0


if __name__ == "__main__": raise SystemExit(main())
