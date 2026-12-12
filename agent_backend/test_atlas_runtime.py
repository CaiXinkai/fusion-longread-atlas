import os
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from contextlib import closing
from atlas_runtime import journal, dispatch


class RuntimeTest(unittest.TestCase):
    def test_journal(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, ATLAS_STATE_DIR=root):
            journal()
            reply = SimpleNamespace(request_id=None, tools_used=["x"], citations=[])
            result = dispatch("secret", "local", {"local": lambda _: reply})
            self.assertTrue(result.request_id)
            with self.assertRaises(KeyError):
                dispatch("secret", "invalid", {})
            with closing(sqlite3.connect(root+"/agent_runs.sqlite")) as db:
                rows = db.execute("SELECT * FROM agent_runs_v1 ORDER BY rowid").fetchall()
                self.assertEqual([r[4] for r in rows], ["ok", "error"])
                self.assertNotIn("secret", str(rows))
