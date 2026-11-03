from __future__ import annotations

import json
import os
import tempfile
import textwrap
import unittest
from pathlib import Path

from skill_executor import (
    SkillExecutionError,
    SkillExecutor,
    SkillRegistry,
    parameters_to_argv,
    validate_parameters,
)


def create_skill(
    root: Path,
    name: str,
    script: str,
    *,
    timeout: int = 5,
    output_limit: int = 4096,
    parameter_schema: dict | None = None,
) -> None:
    package = root / name
    scripts = package / "scripts"
    scripts.mkdir(parents=True)
    schema = parameter_schema or {
        "type": "object",
        "properties": {"value": {"type": "string", "minLength": 1, "maxLength": 100}},
        "required": ["value"],
        "additionalProperties": False,
    }
    metadata = {
        "name": name,
        "version": "1.0.0",
        "description": "Temporary execution test Skill.",
        "entrypoint": "scripts/query.py",
        "api_method": "GET",
        "api_path": "/api/v1/metadata",
        "timeout_seconds": timeout,
        "max_output_bytes": output_limit,
        "parameters": schema,
        "examples": [{"question": "test", "arguments": {next(iter(schema.get("properties", {})), ""): "x"}}],
        "evidence_boundaries": ["Test only."],
    }
    (package / "SKILL.md").write_text(
        "---\n" + json.dumps(metadata) + "\n---\n# Test\nReviewed test instructions.\n",
        encoding="utf-8",
    )
    (scripts / "query.py").write_text(textwrap.dedent(script), encoding="utf-8")


class SkillExecutorTests(unittest.TestCase):
    def test_registry_uses_explicit_allowlist(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            create_skill(root, "allowed-skill", "print('{}')")
            create_skill(root, "other-skill", "print('{}')")
            registry = SkillRegistry(root, {"allowed-skill"})
            self.assertEqual(registry.names(), ["allowed-skill"])
            with self.assertRaises(SkillExecutionError) as caught:
                registry.get("other-skill")
            self.assertEqual(caught.exception.code, "SKILL_NOT_ALLOWED")

    def test_parameter_validation_fails_closed(self):
        schema = {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 10}},
            "required": ["limit"],
            "additionalProperties": False,
        }
        with self.assertRaises(SkillExecutionError):
            validate_parameters({"limit": 1, "extra": True}, schema)
        with self.assertRaises(SkillExecutionError):
            validate_parameters({"limit": 11}, schema)
        with self.assertRaises(SkillExecutionError) as caught:
            validate_parameters({"limit": 1, "extra": "../../secret"}, schema)
        self.assertEqual(caught.exception.code, "INVALID_PARAMETERS")

    def test_dangerous_text_is_rejected(self):
        schema = {
            "type": "object",
            "properties": {"query": {"type": "string", "maxLength": 100}},
            "required": ["query"],
            "additionalProperties": False,
        }
        for value in ("../../secret", "https://example.org", "ALK;whoami", "x\nnext"):
            with self.assertRaises(SkillExecutionError) as caught:
                validate_parameters({"query": value}, schema)
            self.assertEqual(caught.exception.code, "DANGEROUS_PARAMETER")

    def test_parameter_conversion_is_deterministic(self):
        self.assertEqual(
            parameters_to_argv({"isoform_ids": ["a", "b"], "include_sequence": True, "unused": None}),
            ["--include-sequence", "--isoform-id", "a", "--isoform-id", "b"],
        )

    def test_successful_execution_validates_json_and_cleans_workdir(self):
        script = """
            import argparse, json, os
            parser = argparse.ArgumentParser()
            parser.add_argument('--value', required=True)
            args = parser.parse_args()
            print(json.dumps({'meta': {'value': args.value}, 'data': {'cwd': os.getcwd(), 'openai_key_present': bool(os.getenv('OPENAI_API_KEY'))}}))
        """
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            create_skill(root, "success-skill", script)
            executor = SkillExecutor(SkillRegistry(root))
            previous = os.environ.get("OPENAI_API_KEY")
            os.environ["OPENAI_API_KEY"] = "must-not-reach-child"
            try:
                result = executor.execute("success-skill", {"value": "ALK"}, "exec-success")
            finally:
                if previous is None:
                    os.environ.pop("OPENAI_API_KEY", None)
                else:
                    os.environ["OPENAI_API_KEY"] = previous
            self.assertEqual(result.record.status, "completed")
            self.assertEqual(result.output["meta"]["value"], "ALK")
            self.assertFalse(result.output["data"]["openai_key_present"])
            self.assertFalse(Path(result.output["data"]["cwd"]).exists())
            self.assertEqual(len(result.record.script_sha256), 64)

    def test_timeout_terminates_process(self):
        script = """
            import argparse, time
            parser = argparse.ArgumentParser()
            parser.add_argument('--value')
            parser.parse_args()
            time.sleep(5)
        """
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            create_skill(root, "timeout-skill", script, timeout=1)
            executor = SkillExecutor(SkillRegistry(root))
            with self.assertRaises(SkillExecutionError) as caught:
                executor.execute("timeout-skill", {"value": "x"}, "exec-timeout")
            self.assertEqual(caught.exception.code, "EXECUTION_TIMEOUT")

    def test_output_limit_is_enforced(self):
        script = """
            import argparse
            parser = argparse.ArgumentParser()
            parser.add_argument('--value')
            parser.parse_args()
            print('x' * 5000)
        """
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            create_skill(root, "large-output-skill", script, output_limit=1024)
            executor = SkillExecutor(SkillRegistry(root))
            with self.assertRaises(SkillExecutionError) as caught:
                executor.execute("large-output-skill", {"value": "x"}, "exec-large")
            self.assertEqual(caught.exception.code, "OUTPUT_LIMIT_EXCEEDED")

    def test_invalid_json_and_nonzero_exit_fail(self):
        cases = (
            ("invalid-json-skill", "print('not-json')", "INVALID_OUTPUT"),
            ("failed-skill", "raise SystemExit(7)", "SCRIPT_FAILED"),
        )
        for name, script, code in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                create_skill(root, name, script)
                executor = SkillExecutor(SkillRegistry(root))
                with self.assertRaises(SkillExecutionError) as caught:
                    executor.execute(name, {"value": "x"}, "exec-failure")
                self.assertEqual(caught.exception.code, code)


if __name__ == "__main__":
    unittest.main()
