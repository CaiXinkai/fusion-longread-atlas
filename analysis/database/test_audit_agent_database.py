from __future__ import annotations

import importlib.util
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path


MODULE_PATH = Path(__file__).with_name("audit_agent_database.py")
SPEC = importlib.util.spec_from_file_location("audit_agent_database", MODULE_PATH)
audit_module = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(audit_module)


class AgentDatabaseAuditTests(unittest.TestCase):
    def test_version_tuple_rejects_non_numeric_versions(self):
        self.assertEqual(audit_module.version_tuple("1.2.0"), (1, 2, 0))
        self.assertEqual(audit_module.version_tuple("development"), ())

    def test_missing_schema_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = Path(temporary_directory) / "incomplete.sqlite"
            with closing(sqlite3.connect(database)) as connection:
                connection.execute(
                    "CREATE TABLE pipeline_run (run_id TEXT, created_at TEXT, "
                    "schema_version TEXT, source_fingerprint TEXT)"
                )
                connection.execute(
                    "INSERT INTO pipeline_run VALUES ('r1','2026-01-01','1.2.0','x')"
                )
                connection.commit()
            with self.assertRaises(sqlite3.OperationalError):
                audit_module.audit(database)


if __name__ == "__main__":
    unittest.main()
