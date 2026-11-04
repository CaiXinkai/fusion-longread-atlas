from __future__ import annotations

import sqlite3
import tempfile
import unittest
import importlib.util
from pathlib import Path

_REPOSITORY_PATH = Path(__file__).resolve().parent / "data_api" / "repository.py"
_SPEC = importlib.util.spec_from_file_location("pcfria_test_repository", _REPOSITORY_PATH)
assert _SPEC and _SPEC.loader
_MODULE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)
ReadOnlyRepository = _MODULE.ReadOnlyRepository


class LiteratureGenePairsTests(unittest.TestCase):
    def test_lists_only_pairs_with_imported_literature(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "fixture.sqlite"
            db = sqlite3.connect(database)
            db.executescript("""
            CREATE TABLE pipeline_run(run_id TEXT,created_at TEXT,schema_version TEXT,source_fingerprint TEXT);
            CREATE TABLE gene_pair(gene_pair_id TEXT PRIMARY KEY,fusion_name TEXT,left_gene TEXT,right_gene TEXT);
            CREATE TABLE entity_annotation(annotation_id TEXT PRIMARY KEY,entity_type TEXT,entity_id TEXT,
              annotation_type TEXT,source_record_id TEXT);
            INSERT INTO pipeline_run VALUES('run','2026-11-04','1.4.0','fixture');
            INSERT INTO gene_pair VALUES('EML4|ALK','EML4--ALK','EML4','ALK');
            INSERT INTO gene_pair VALUES('BCR|ABL1','BCR--ABL1','BCR','ABL1');
            INSERT INTO entity_annotation VALUES('a1','gene_pair','EML4|ALK','LITERATURE_CLAIM','doi:1');
            INSERT INTO entity_annotation VALUES('a2','gene_pair','EML4|ALK','LITERATURE_MENTION','doi:1');
            """)
            db.commit(); db.close()
            data, release = ReadOnlyRepository(database).literature_gene_pairs(10)
            self.assertEqual(data["gene_pair_count"], 1)
            self.assertEqual(data["gene_pairs"][0]["gene_pair_id"], "EML4|ALK")
            self.assertEqual(data["gene_pairs"][0]["source_record_count"], 1)
            self.assertEqual(release["schema_version"], "1.4.0")


if __name__ == "__main__":
    unittest.main()
