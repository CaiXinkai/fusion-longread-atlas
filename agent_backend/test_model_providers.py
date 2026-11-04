from __future__ import annotations

import json
import os
import unittest
from unittest.mock import patch

import app
from skill_llm import DeepSeekClient


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class ModelProviderTests(unittest.TestCase):
    def test_deepseek_is_only_advertised_when_server_key_exists(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(app.available_model_providers(), {"available": ["ollama"], "default": "ollama"})
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "secret", "HERMES_MODEL_PROVIDER": "deepseek"}, clear=True):
            self.assertEqual(
                app.available_model_providers(),
                {"available": ["ollama", "deepseek"], "default": "deepseek"},
            )

    def test_deepseek_client_returns_json_without_exposing_key(self):
        captured = {}

        def fake_urlopen(request, timeout):
            captured["authorization"] = request.headers.get("Authorization")
            captured["payload"] = json.loads(request.data.decode("utf-8"))
            return FakeResponse({"choices": [{"message": {"content": '{"action":"final"}'}}]})

        environment = {
            "DEEPSEEK_API_KEY": "server-only-secret",
            "DEEPSEEK_BASE_URL": "https://api.deepseek.com",
            "DEEPSEEK_MODEL": "deepseek-chat",
        }
        with patch.dict(os.environ, environment, clear=True), patch("skill_llm.urlopen", side_effect=fake_urlopen):
            answer = DeepSeekClient().chat([{"role": "user", "content": "test"}], {"type": "object"})
        self.assertEqual(answer, '{"action":"final"}')
        self.assertEqual(captured["authorization"], "Bearer server-only-secret")
        self.assertEqual(captured["payload"]["response_format"], {"type": "json_object"})

    def test_deepseek_rejects_untrusted_base_url(self):
        with patch.dict(os.environ, {
            "DEEPSEEK_API_KEY": "secret",
            "DEEPSEEK_BASE_URL": "https://example.org",
        }, clear=True):
            with self.assertRaises(ValueError):
                DeepSeekClient()


if __name__ == "__main__":
    unittest.main()
