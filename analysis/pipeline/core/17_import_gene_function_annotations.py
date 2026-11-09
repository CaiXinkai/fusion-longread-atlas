#!/usr/bin/env python3
"""Download and import provenance-rich gene function labels.

The source cache makes database rebuilds reproducible. Re-running replaces only
records belonging to the six source releases managed by this script.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import sqlite3
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

SOURCES = {
    "kinhub": ("KinHub/OpenKinome", "2026-11-09 snapshot", "https://raw.githubusercontent.com/openkinome/kinodata/master/data/KinHubKinaseList.csv", "CC BY 4.0", "Manning et al., Science 2002; KinHub/OpenKinome"),
    "humantfs": ("The Human Transcription Factors", "v1.01", "https://humantfs.ccbr.utoronto.ca/download/v_1.01/TF_names_v_1.01.txt", "See source", "Lambert et al., Cell 2018, PMID: 29425488"),
    "hgnc": ("HGNC", "2026-11-09 approved-symbol snapshot", "https://www.genenames.org/cgi-bin/download/custom?col=gd_app_sym&col=gd_locus_group&col=gd_locus_type&status=Approved&format=text&submit=submit", "HGNC data license", "HUGO Gene Nomenclature Committee"),
    "oncokb": ("OncoKB Cancer Gene List", "v7.5 (2026-08-28)", "https://www.oncokb.org/api/v1/utils/cancerGeneList.txt", "OncoKB terms of use", "Suehnholz et al. 2024; Chakravarty et al. 2017"),
    "epifactors": ("EpiFactors", "2.1 (2024-09-10)", "https://epifactors.autosome.org/public_data/v2.1/EpiGenes_main.csv", "See source", "Medvedeva et al., Database 2015; Martens et al., NAR 2023"),
}


def fetch(source_id: str, cache: Path, refresh: bool) -> bytes:
    suffix = ".csv" if source_id in {"kinhub", "epifactors"} else ".txt"
    path = cache / f"{source_id}{suffix}"
    if refresh or not path.is_file():
        request = urllib.request.Request(SOURCES[source_id][2], headers={"User-Agent": "FusionAtlasGeneAnnotation/1.0"})
        data = urllib.request.urlopen(request, timeout=60).read()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return path.read_bytes()


def parse(source_id: str, data: bytes):
    text = data.decode("utf-8-sig")
    if source_id == "kinhub":
        for row in csv.DictReader(io.StringIO(text)):
            yield row.get("HGNC\xa0Name", "").strip(), "KINASE", row.get("UniprotID", ""), row.get("Kinase Name", "")
    elif source_id == "humantfs":
        for symbol in text.splitlines():
            if symbol.strip():
                yield symbol.strip(), "TRANSCRIPTION_FACTOR", symbol.strip(), "Lambert et al. curated TF"
    elif source_id == "hgnc":
        for row in csv.DictReader(io.StringIO(text), delimiter="\t"):
            if row.get("Locus type") == "RNA, long non-coding":
                yield row["Approved symbol"].strip(), "LNCRNA", row["Approved symbol"].strip(), row["Locus type"]
    elif source_id == "oncokb":
        for row in csv.DictReader(io.StringIO(text), delimiter="\t"):
            gene, role = row["Hugo Symbol"].strip(), row.get("Gene Type", "").upper()
            if "ONCOGENE" in role:
                yield gene, "ONCOGENE", row.get("Entrez Gene ID", ""), role
            if "TSG" in role:
                yield gene, "TUMOR_SUPPRESSOR", row.get("Entrez Gene ID", ""), role
    else:
        for row in csv.DictReader(io.StringIO(text)):
            function = row.get("Function", "")
            parts = {part.strip() for part in function.split(",")}
            enzymatic = any(part in {"Histone modification write", "Histone modification writer", "Histone modification erase", "DNA modification"} for part in parts)
            if enzymatic:
                yield row["HGNC_symbol"].strip(), "EPIGENETIC_MODIFIER", row.get("HGNC_ID", ""), f"{function}; {row.get('Modification', '')}"


def ensure_schema(db: sqlite3.Connection, schema_path: Path):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='gene_function_annotation'").fetchone():
        return
    schema = schema_path.read_text(encoding="utf-8")
    start = schema.index("CREATE TABLE gene_function_annotation")
    end = schema.index(";", start) + 1
    db.execute(schema[start:end])
    db.execute("CREATE INDEX IF NOT EXISTS idx_gene_function_type_symbol ON gene_function_annotation(function_type, gene_symbol)")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", default="analysis/database/fusion_longread_core.sqlite")
    parser.add_argument("--cache", default="analysis/reference/gene_function_annotations")
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[3]
    cache, now = (root / args.cache).resolve(), datetime.now(timezone.utc).isoformat()
    db = sqlite3.connect((root / args.database).resolve())
    db.execute("PRAGMA foreign_keys=ON")
    ensure_schema(db, Path(__file__).with_name("09_schema.sql"))
    genes = {row[0] for row in db.execute("SELECT left_gene FROM gene_pair UNION SELECT right_gene FROM gene_pair")}
    summary = {}
    for source_id in SOURCES:
        data = fetch(source_id, cache, args.refresh)
        name, version, url, license_name, citation = SOURCES[source_id]
        checksum = hashlib.sha256(data).hexdigest()
        db.execute("DELETE FROM gene_function_annotation WHERE source_id=?", (source_id,))
        db.execute("INSERT OR REPLACE INTO annotation_source(source_id,source_name,source_version,source_url,source_license,retrieved_at,source_checksum_sha256,citation) VALUES (?,?,?,?,?,?,?,?)", (source_id, name, version, url, license_name, now, checksum, citation))
        imported = 0
        for gene, role, record_id, detail in parse(source_id, data):
            if gene and gene in genes:
                db.execute("INSERT OR REPLACE INTO gene_function_annotation VALUES (?,?,?,?,?,?)", (gene, role, source_id, record_id or None, detail or None, now))
                imported += 1
        summary[source_id] = imported
    db.commit()
    total = db.execute("SELECT COUNT(*) FROM gene_function_annotation").fetchone()[0]
    print(f"Imported {total} gene-role assignments represented in this atlas: {summary}")
    db.close()


if __name__ == "__main__":
    main()
