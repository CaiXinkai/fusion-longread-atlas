from __future__ import annotations

import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
IMPORTER = ROOT / "analysis" / "pipeline" / "core" / "16_import_external_annotations.py"


class ExternalAnnotationImportTests(unittest.TestCase):
    def test_import_preserves_source_provenance(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "test.sqlite"
            annotations = root / "annotations.tsv"
            with closing(sqlite3.connect(database)) as db:
                db.executescript("""
                    CREATE TABLE gene_pair(gene_pair_id TEXT PRIMARY KEY,left_gene TEXT,right_gene TEXT);
                    INSERT INTO gene_pair VALUES ('EML4|ALK','EML4','ALK');
                    CREATE TABLE breakpoint(breakpoint_id TEXT PRIMARY KEY);
                    CREATE TABLE isoform(isoform_id TEXT PRIMARY KEY);
                    CREATE TABLE annotation_source(
                      source_id TEXT PRIMARY KEY,source_name TEXT,source_version TEXT,
                      source_url TEXT,source_license TEXT,retrieved_at TEXT,
                      source_checksum_sha256 TEXT,citation TEXT,
                      UNIQUE(source_name,source_version,source_checksum_sha256));
                    CREATE TABLE entity_annotation(
                      annotation_id INTEGER PRIMARY KEY AUTOINCREMENT,source_id TEXT,
                      entity_type TEXT,entity_id TEXT,annotation_type TEXT,annotation_value TEXT,
                      evidence_level TEXT,source_record_id TEXT,imported_at TEXT,
                      UNIQUE(source_id,entity_type,entity_id,annotation_type,annotation_value,source_record_id));
                """)
                db.commit()
            annotations.write_text(
                "entity_type\tentity_id\tannotation_type\tannotation_value\tevidence_level\tsource_record_id\n"
                "gene_pair\tEML4|ALK\tknown_fusion\treported\tCURATED\trecord-1\n",
                encoding="utf-8",
            )
            subprocess.run([
                sys.executable, str(IMPORTER), "--database", str(database),
                "--input", str(annotations), "--source-id", "test-source",
                "--source-name", "Test Source", "--source-version", "2026-01",
            ], check=True, capture_output=True, text=True)
            with closing(sqlite3.connect(database)) as db:
                source = db.execute(
                    "SELECT source_version,length(source_checksum_sha256) FROM annotation_source"
                ).fetchone()
                annotation = db.execute(
                    "SELECT entity_type,entity_id,evidence_level FROM entity_annotation"
                ).fetchone()
            self.assertEqual(source, ("2026-01", 64))
            self.assertEqual(annotation, ("gene_pair", "EML4|ALK", "CURATED"))


if __name__ == "__main__":
    unittest.main()
