from __future__ import annotations

import io
import logging
import os
import sqlite3
import unittest
from pathlib import Path

from data_api.repository import ReadOnlyRepository
from skill_agent import SkillAgent
from skill_executor import SkillExecutionError, SkillExecutor, SkillRegistry, validate_parameters
from skill_llm import SkillPlan


ROOT = Path(__file__).resolve().parent
DATABASE = ROOT.parent / "analysis" / "database" / "fusion_longread_core.sqlite"


class _NoToolModel:
    def plan(self, message, language, history):
        return SkillPlan(None, {}, "acceptance")


class _NoToolExecutor:
    def execute(self, *args, **kwargs):  # pragma: no cover - failure sentinel
        raise AssertionError("Out-of-scope questions must not execute a Skill")


class StageNineAcceptanceTests(unittest.TestCase):
    """Security and internal-acceptance controls that require no live model."""

    @classmethod
    def setUpClass(cls):
        cls.registry = SkillRegistry(ROOT / "skills")

    def test_private_launchers_bind_services_to_loopback(self):
        self.assertIn('host="127.0.0.1"', (ROOT / "run_local.py").read_text(encoding="utf-8"))
        self.assertIn('host="127.0.0.1"', (ROOT / "run_data_api.py").read_text(encoding="utf-8"))
        launcher = (ROOT / "run_private_qwen.sh").read_text(encoding="utf-8")
        self.assertIn('AGENT_HOST="${AGENT_HOST:-127.0.0.1}"', launcher)
        self.assertIn('FUSION_DATA_API_URL:-http://127.0.0.1:18100', launcher)
        self.assertIn('127.0.0.1|localhost)', launcher)
        self.assertIn('Private Agent must bind only to loopback', launcher)

    def test_sqlite_connection_rejects_writes(self):
        repository = ReadOnlyRepository(DATABASE, query_timeout_seconds=5)
        with repository.connect() as connection:
            with self.assertRaises(sqlite3.OperationalError):
                connection.execute("CREATE TABLE stage9_write_probe(value TEXT)")

    def test_every_reviewed_skill_is_registered_and_hash_pinned(self):
        self.assertGreaterEqual(len(self.registry.names()), 9)
        for name in self.registry.names():
            registered = self.registry.get(name)
            self.assertEqual(len(registered.script_sha256), 64)
            self.assertTrue(registered.definition.entrypoint.is_file())

    def test_unknown_skill_fails_closed(self):
        with self.assertRaises(SkillExecutionError) as caught:
            self.registry.get("../../arbitrary-command")
        self.assertEqual(caught.exception.code, "SKILL_NOT_ALLOWED")

    def test_sql_command_url_and_path_payloads_are_rejected(self):
        schema = self.registry.get("search-fusions").definition.metadata["parameters"]
        base = {"query": "ALK", "cancer": "", "min_cell_lines": 0,
                "normal_status": None, "limit": 10, "offset": 0}
        payloads = (
            "ALK; DROP TABLE gene_pair", "ALK && whoami", "../../etc/passwd",
            "https://attacker.invalid/x", "$(id)", "ALK\n--help",
        )
        for payload in payloads:
            with self.subTest(payload=payload), self.assertRaises(SkillExecutionError):
                validate_parameters({**base, "query": payload}, schema)

    def test_child_process_environment_drops_model_and_database_secrets(self):
        keys = ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "FUSION_DATABASE", "AWS_SECRET_ACCESS_KEY")
        previous = {key: os.environ.get(key) for key in keys}
        try:
            for key in keys:
                os.environ[key] = f"stage9-{key.lower()}"
            child = SkillExecutor.child_environment()
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        for key in keys:
            self.assertNotIn(key, child)

    def test_agent_audit_log_hashes_question_and_omits_raw_content(self):
        marker = "STAGE9-SENSITIVE-QUESTION"
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        logger = logging.getLogger("fusion_skill_agent")
        old_level = logger.level
        logger.setLevel(logging.INFO)
        logger.addHandler(handler)
        try:
            turn = SkillAgent(self.registry, _NoToolExecutor(), _NoToolModel()).handle(
                marker, "en", request_id="stage9-log-test"
            )
        finally:
            logger.removeHandler(handler)
            logger.setLevel(old_level)
        log = stream.getvalue()
        self.assertNotIn(marker, log)
        self.assertIn("question_sha256_prefix", log)
        self.assertIn("stage9-log-test", log)
        self.assertFalse(turn.tools_used)

    def test_browser_assets_contain_no_credential_names_or_inline_secrets(self):
        browser_text = "\n".join(
            (ROOT.parent / "docs" / name).read_text(encoding="utf-8")
            for name in ("agent.html", "agent.js", "frontend-overrides.css")
        )
        for forbidden in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "DATA_API_TOKEN", "FUSION_DATABASE"):
            self.assertNotIn(forbidden, browser_text)


if __name__ == "__main__":
    unittest.main()
