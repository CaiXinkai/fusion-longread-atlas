"""Fail-closed registry and subprocess executor for reviewed Skill packages."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from skill_schema import SkillDefinition, discover_skills


LOGGER = logging.getLogger("fusion_skill_executor")
LOGGER.setLevel(logging.INFO)
SAFE_ENVIRONMENT_KEYS = {
    "DATA_API_TOKEN", "FUSION_DATA_API_URL", "SKILL_API_TIMEOUT",
    "PATH", "SYSTEMROOT", "WINDIR", "TMP", "TEMP", "HOME", "USERPROFILE",
}
FORBIDDEN_TEXT = ("\x00", "\r", "\n", "../", "..\\", "://", ";", "&&", "||", "`", "$(")


class SkillExecutionError(RuntimeError):
    """A safe, user-displayable execution failure."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class RegisteredSkill:
    definition: SkillDefinition
    script_sha256: str


@dataclass
class ExecutionRecord:
    execution_id: str
    skill: str
    script_sha256: str
    status: str
    started_at_epoch: float
    duration_ms: float
    exit_code: int | None
    output_bytes: int
    error_code: str | None = None

    def public_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SkillExecutionResult:
    record: ExecutionRecord
    output: dict[str, Any]


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def validate_string(value: Any, schema: dict[str, Any], location: str) -> None:
    if not isinstance(value, str):
        raise SkillExecutionError("INVALID_PARAMETERS", f"{location} must be a string")
    if len(value) < schema.get("minLength", 0) or len(value) > schema.get("maxLength", 10_000):
        raise SkillExecutionError("INVALID_PARAMETERS", f"{location} has an invalid length")
    if any(token in value for token in FORBIDDEN_TEXT):
        raise SkillExecutionError("DANGEROUS_PARAMETER", f"{location} contains a forbidden token")
    if value.startswith("-"):
        raise SkillExecutionError("DANGEROUS_PARAMETER", f"{location} cannot start with '-'")


def validate_value(value: Any, schema: dict[str, Any], location: str) -> None:
    expected = schema.get("type")
    allowed_types = expected if isinstance(expected, list) else [expected]
    if value is None:
        if "null" not in allowed_types:
            raise SkillExecutionError("INVALID_PARAMETERS", f"{location} cannot be null")
        return
    if "string" in allowed_types and isinstance(value, str):
        validate_string(value, schema, location)
    elif "integer" in allowed_types and isinstance(value, int) and not isinstance(value, bool):
        if value < schema.get("minimum", value) or value > schema.get("maximum", value):
            raise SkillExecutionError("INVALID_PARAMETERS", f"{location} is outside the allowed range")
    elif "boolean" in allowed_types and isinstance(value, bool):
        pass
    elif "array" in allowed_types and isinstance(value, list):
        minimum = schema.get("minItems", 0)
        maximum = schema.get("maxItems", 100)
        if not minimum <= len(value) <= maximum:
            raise SkillExecutionError("INVALID_PARAMETERS", f"{location} has an invalid item count")
        if schema.get("uniqueItems") and len({json.dumps(item, sort_keys=True) for item in value}) != len(value):
            raise SkillExecutionError("INVALID_PARAMETERS", f"{location} must contain unique items")
        for index, item in enumerate(value):
            validate_value(item, schema.get("items", {}), f"{location}[{index}]")
    else:
        raise SkillExecutionError("INVALID_PARAMETERS", f"{location} has an invalid type")
    if "enum" in schema and value not in schema["enum"]:
        raise SkillExecutionError("INVALID_PARAMETERS", f"{location} is not an allowed value")


def validate_parameters(parameters: Any, schema: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(parameters, dict):
        raise SkillExecutionError("INVALID_PARAMETERS", "Skill parameters must be an object")
    properties = schema.get("properties", {})
    required = set(schema.get("required", []))
    extra = set(parameters) - set(properties)
    missing = required - set(parameters)
    if extra:
        raise SkillExecutionError("INVALID_PARAMETERS", f"Unexpected parameters: {', '.join(sorted(extra))}")
    if missing:
        raise SkillExecutionError("INVALID_PARAMETERS", f"Missing parameters: {', '.join(sorted(missing))}")
    for key, value in parameters.items():
        validate_value(value, properties[key], key)
    return parameters


def parameters_to_argv(parameters: dict[str, Any]) -> list[str]:
    argv: list[str] = []
    for key in sorted(parameters):
        value = parameters[key]
        if value is None or value is False:
            continue
        flag_key = key[:-1] if isinstance(value, list) and key.endswith("s") else key
        flag = "--" + flag_key.replace("_", "-")
        if value is True:
            argv.append(flag)
        elif isinstance(value, list):
            for item in value:
                argv.extend((flag, str(item)))
        else:
            argv.extend((flag, str(value)))
    return argv


def validate_output(payload: bytes) -> dict[str, Any]:
    try:
        output = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SkillExecutionError("INVALID_OUTPUT", "Skill did not return one valid UTF-8 JSON document") from exc
    if not isinstance(output, dict) or set(output) != {"meta", "data"}:
        raise SkillExecutionError("INVALID_OUTPUT", "Skill output must contain exactly meta and data")
    if not isinstance(output["meta"], dict):
        raise SkillExecutionError("INVALID_OUTPUT", "Skill output meta must be an object")
    return output


class SkillRegistry:
    def __init__(self, skills_root: str | Path, allowlist: set[str] | None = None):
        discovered = discover_skills(skills_root)
        available = {skill.name: skill for skill in discovered}
        approved = set(available) if allowlist is None else set(allowlist)
        unknown = approved - set(available)
        if unknown:
            raise ValueError(f"Allowlist contains unknown Skills: {', '.join(sorted(unknown))}")
        self._skills: dict[str, RegisteredSkill] = {}
        for name in sorted(approved):
            definition = available[name]
            script = definition.entrypoint
            if script.is_symlink():
                raise ValueError(f"Skill entrypoint cannot be a symlink: {name}")
            self._skills[name] = RegisteredSkill(definition, file_sha256(script))

    def names(self) -> list[str]:
        return list(self._skills)

    def summaries(self) -> list[dict[str, str]]:
        return [registered.definition.summary() for registered in self._skills.values()]

    def get(self, name: str) -> RegisteredSkill:
        try:
            return self._skills[name]
        except KeyError as exc:
            raise SkillExecutionError("SKILL_NOT_ALLOWED", "Requested Skill is not allowlisted") from exc


class SkillExecutor:
    def __init__(self, registry: SkillRegistry):
        self.registry = registry

    @staticmethod
    def child_environment() -> dict[str, str]:
        environment = {key: value for key, value in os.environ.items() if key.upper() in SAFE_ENVIRONMENT_KEYS}
        environment.update({"PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"})
        return environment

    def execute(self, name: str, parameters: dict[str, Any], execution_id: str) -> SkillExecutionResult:
        if not execution_id or len(execution_id) > 128 or any(x in execution_id for x in FORBIDDEN_TEXT):
            raise SkillExecutionError("INVALID_EXECUTION_ID", "Invalid execution ID")
        registered = self.registry.get(name)
        definition = registered.definition
        validate_parameters(parameters, definition.metadata["parameters"])
        command = [sys.executable, "-I", str(definition.entrypoint), *parameters_to_argv(parameters)]
        timeout = definition.metadata["timeout_seconds"]
        output_limit = definition.metadata["max_output_bytes"]
        started_epoch = time.time()
        started = time.monotonic()
        status = "failed"
        exit_code: int | None = None
        output_bytes = 0
        error_code: str | None = None
        try:
            with tempfile.TemporaryDirectory(prefix="fusion-skill-") as workdir, tempfile.TemporaryFile() as stdout_file, tempfile.TemporaryFile() as stderr_file:
                process = subprocess.Popen(
                    command,
                    cwd=workdir,
                    env=self.child_environment(),
                    stdin=subprocess.DEVNULL,
                    stdout=stdout_file,
                    stderr=stderr_file,
                    shell=False,
                    close_fds=True,
                )
                try:
                    exit_code = process.wait(timeout=timeout)
                except subprocess.TimeoutExpired as exc:
                    process.terminate()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=2)
                    error_code = "EXECUTION_TIMEOUT"
                    raise SkillExecutionError(error_code, "Skill execution exceeded its time limit") from exc
                stdout_file.seek(0, os.SEEK_END)
                output_bytes = stdout_file.tell()
                stderr_file.seek(0, os.SEEK_END)
                stderr_bytes = stderr_file.tell()
                if output_bytes > output_limit or stderr_bytes > 64_000:
                    error_code = "OUTPUT_LIMIT_EXCEEDED"
                    raise SkillExecutionError(error_code, "Skill output exceeded its configured limit")
                stderr_file.seek(0)
                stderr_text = stderr_file.read().decode("utf-8", errors="replace")[:2000].strip()
                if exit_code != 0:
                    error_code = "SCRIPT_FAILED"
                    LOGGER.warning("skill=%s execution_id=%s exit=%s stderr=%r", name, execution_id, exit_code, stderr_text)
                    raise SkillExecutionError(error_code, "Skill script failed")
                stdout_file.seek(0)
                output = validate_output(stdout_file.read())
                status = "completed"
        except SkillExecutionError as exc:
            error_code = error_code or exc.code
            raise
        finally:
            record = ExecutionRecord(
                execution_id=execution_id,
                skill=name,
                script_sha256=registered.script_sha256,
                status=status,
                started_at_epoch=started_epoch,
                duration_ms=round((time.monotonic() - started) * 1000, 2),
                exit_code=exit_code,
                output_bytes=output_bytes,
                error_code=error_code,
            )
            LOGGER.info("skill_execution=%s", json.dumps(record.public_dict(), sort_keys=True))
        return SkillExecutionResult(record=record, output=output)
