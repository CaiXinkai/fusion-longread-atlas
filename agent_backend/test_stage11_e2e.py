from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from deployment import run_stage11_e2e


class StageElevenE2ETests(unittest.TestCase):
    def test_upload_bundle_excludes_runtime_secrets_database_and_venv(self):
        script = (Path(__file__).resolve().parent / "deployment" / "upload_private_bundle.ps1").read_text(encoding="utf-8")
        for exclusion in ("agent_backend/.venv", "private.env", "*.sqlite", "*.db"):
            self.assertIn(exclusion, script)
        self.assertIn('$MyInvocation.MyCommand.Path', script)
        self.assertIn('Join-Path $scriptDirectory "..\\.."', script)
        self.assertIn("scp", script)
        self.assertIn("ssh", script)

    def test_refuses_non_loopback_agent(self):
        with self.assertRaises(ValueError):
            run_stage11_e2e.run("http://121.192.178.228:18000")

    def test_live_contract_passes_without_recording_questions_or_answers(self):
        skills = iter(("atlas-overview", "search-fusions", "methodology", "normal-evidence", "nl2sql"))

        def fake_request(base, path, payload=None, timeout=240):
            if path == "/api/ready":
                return {"status": "ready", "mode": "skill_agent"}
            return {
                "mode": "skill_agent", "skill": next(skills), "request_id": "request-id",
                "answer": "bounded answer", "evidence": {"execution_status": "completed"},
            }

        with patch.object(run_stage11_e2e, "request_json", side_effect=fake_request):
            report = run_stage11_e2e.run("http://127.0.0.1:18000")
        self.assertEqual(report["status"], "passed")
        self.assertFalse(report["questions_or_answers_recorded"])
        self.assertNotIn("answer", str(report).lower().replace("questions_or_answers_recorded", ""))

    def test_report_writer_contains_only_summary(self):
        report = {
            "stage": 11, "profile": "private-live-e2e", "status": "passed",
            "results": [], "questions_or_answers_recorded": False, "contains_secrets": False,
        }
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(run_stage11_e2e, "run", return_value=report), \
                patch("sys.argv", ["run_stage11_e2e.py", "--json-report", str(Path(directory) / "report.json")]), \
                contextlib.redirect_stdout(io.StringIO()):
            status = run_stage11_e2e.main()
            text = (Path(directory) / "report.json").read_text(encoding="utf-8")
        self.assertEqual(status, 0)
        self.assertNotIn("API_KEY", text)
        self.assertNotIn("FUSION_DATABASE", text)


if __name__ == "__main__":
    unittest.main()
