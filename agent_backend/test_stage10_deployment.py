from __future__ import annotations

import contextlib
import io
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import app
from deployment import check_private_stack


ROOT = Path(__file__).resolve().parent
DEPLOYMENT = ROOT / "deployment"


class StageTenDeploymentTests(unittest.TestCase):
    def test_environment_template_contains_placeholders_not_cloud_keys(self):
        content = (DEPLOYMENT / "private.env.example").read_text(encoding="utf-8")
        self.assertIn("DATA_API_TOKEN=REPLACE_WITH_RANDOM_TOKEN", content)
        self.assertIn("AGENT_HOST=127.0.0.1", content)
        self.assertNotIn("OPENAI_API_KEY=", content)
        self.assertNotIn("DEEPSEEK_API_KEY=", content)

    def test_user_service_installer_needs_no_sudo_and_checks_secret_permissions(self):
        installer = (DEPLOYMENT / "install_user_services.sh").read_text(encoding="utf-8")
        self.assertNotIn("sudo ", installer)
        self.assertIn("systemctl --user", installer)
        self.assertIn("chmod 600", installer)
        self.assertIn("NoNewPrivileges=true", installer)
        self.assertIn("PrivateTmp=true", installer)

    def test_private_launcher_does_not_put_internal_token_in_process_arguments(self):
        launcher = (ROOT / "run_private_qwen.sh").read_text(encoding="utf-8")
        self.assertIn("check_data_api_ready.py", launcher)
        self.assertNotIn('X-Internal-Token: ${DATA_API_TOKEN}', launcher)

    def test_uninstaller_does_not_delete_environment_or_database(self):
        script = (DEPLOYMENT / "uninstall_user_services.sh").read_text(encoding="utf-8")
        self.assertNotIn("FUSION_DATABASE", script)
        self.assertNotIn("private.env\"", script)
        self.assertIn("environment file and database were not deleted", script)

    def test_database_updater_is_recoverable_and_schema_gated(self):
        script = (DEPLOYMENT / "update_database_snapshot.sh").read_text(encoding="utf-8")
        self.assertIn("PRAGMA integrity_check", script)
        self.assertIn("(1, 4, 0)", script)
        self.assertIn("Recoverable backup", script)
        self.assertIn("systemctl --user", script)
        self.assertNotIn("rm -rf", script)
        self.assertNotIn("sudo ", script)

    def test_stack_checker_rejects_non_loopback_before_network_access(self):
        output = io.StringIO()
        with patch.dict(os.environ, {"AGENT_URL": "http://0.0.0.0:18000"}, clear=False), \
                contextlib.redirect_stdout(output):
            status = check_private_stack.main()
        self.assertEqual(status, 2)
        self.assertIn("non_loopback_url", output.getvalue())

    def test_stack_checker_accepts_three_ready_services(self):
        observed_timeouts = {}

        def fake_fetch(url, headers=None, timeout=10):
            observed_timeouts[url] = timeout
            if url.endswith("/api/tags"):
                return {"models": [{"name": "qwen3:4b-instruct"}]}
            if ":18100/" in url:
                return {"ready": True}
            return {"status": "ready"}

        output = io.StringIO()
        environment = {
            "AGENT_URL": "http://127.0.0.1:18000",
            "FUSION_DATA_API_URL": "http://127.0.0.1:18100",
            "OLLAMA_BASE_URL": "http://127.0.0.1:11434",
            "DATA_API_TOKEN": "test-only",
        }
        with patch.dict(os.environ, environment, clear=False), \
                patch.object(check_private_stack, "fetch_json", side_effect=fake_fetch), \
                contextlib.redirect_stdout(output):
            status = check_private_stack.main()
        self.assertEqual(status, 0)
        self.assertIn('"status": "passed"', output.getvalue())
        self.assertEqual(observed_timeouts["http://127.0.0.1:18000/api/ready"], 45)

    def test_stack_checker_accepts_configured_loopback_data_api_port(self):
        def fake_fetch(url, headers=None, timeout=10):
            if url.endswith("/api/tags"):
                return {"models": [{"name": "qwen3:4b-instruct"}]}
            return {"ready": True} if ":18101/" in url else {"status": "ready"}

        environment = {
            "AGENT_URL": "http://127.0.0.1:18000",
            "FUSION_DATA_API_URL": "http://127.0.0.1:18101",
            "OLLAMA_BASE_URL": "http://127.0.0.1:11434",
            "DATA_API_TOKEN": "test-only",
        }
        with patch.dict(os.environ, environment, clear=False), \
                patch.object(check_private_stack, "fetch_json", side_effect=fake_fetch):
            self.assertEqual(check_private_stack.main(), 0)

    def test_agent_ready_endpoint_reports_dependency_state_without_details(self):
        client = TestClient(app.app)
        with patch.dict(os.environ, {"SKILL_AGENT_ENABLED": "true"}, clear=False), \
                patch.object(app, "skill_agent_readiness", return_value={
                    "status": "ready", "mode": "skill_agent", "data_api": "ready",
                    "model": "ready", "skills": 9,
                }):
            response = client.get("/api/ready")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["model"], "ready")

        with patch.dict(os.environ, {"SKILL_AGENT_ENABLED": "true"}, clear=False), \
                patch.object(app, "skill_agent_readiness", side_effect=RuntimeError("/secret/path")):
            response = client.get("/api/ready")
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("/secret/path", response.text)


if __name__ == "__main__":
    unittest.main()
