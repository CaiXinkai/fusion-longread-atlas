"""Structured local-LLM planner for guardrailed NL2SQL."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from skill_llm import OllamaClient, OllamaUnavailable

from .catalog import planner_catalog
from .validator import SQLValidationError, SQLValidator, ValidatedSQL


@dataclass(frozen=True)
class SQLPlan:
    action: str
    query: ValidatedSQL | None
    interpretation: str
    assumptions: list[str]
    message: str


SYSTEM = """You are the private Fusion Atlas NL2SQL planner.
Generate analytical SQLite SELECT queries only from the supplied approved schema.
Never use SELECT *, PRAGMA, ATTACH, file functions, writes, DDL, multiple statements, comments, or string interpolation.
Use ? placeholders for every string value, including fixed cohort values such as Cancer or Normal, and return those scalar values in parameters in placeholder order. Never place a quoted string literal in SQL.
Prefer explicit columns, explicit JOIN conditions, cohort denominators, and LIMIT-compatible results.
Correct 'expression' to RECONSTRUCTED_FFPM when that is what the database can support.
If the question is ambiguous about an essential metric, action=clarify and ask one short question.
If it is unrelated, requests clinical advice, database writes, secrets, paths, or forbidden data, action=reject.
Return only the requested JSON object."""


PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["query", "clarify", "reject"]},
        "sql": {"type": "string"},
        "parameters": {"type": "array", "items": {"type": ["string", "number", "integer", "boolean", "null"]}},
        "interpretation": {"type": "string"},
        "assumptions": {"type": "array", "items": {"type": "string"}},
        "message": {"type": "string"},
    },
    "required": ["action", "sql", "parameters", "interpretation", "assumptions", "message"],
    "additionalProperties": False,
}


class NL2SQLPlanner:
    def __init__(self, client: OllamaClient | None = None, validator: SQLValidator | None = None):
        self.client = client or OllamaClient()
        self.validator = validator or SQLValidator()

    def plan(self, question: str, language: str, history: list[dict[str, str]] | None = None) -> SQLPlan:
        messages = [{"role": "system", "content": SYSTEM}]
        for item in (history or [])[-4:]:
            if item.get("role") in {"user", "assistant"}:
                messages.append({"role": item["role"], "content": str(item.get("content", ""))[:1500]})
        messages.append({"role": "user", "content": json.dumps({
            "language": language,
            "question": question,
            "approved_catalog": planner_catalog(),
            "execution_limits": {"max_rows": 100, "max_joins": 6, "single_statement": True},
        }, ensure_ascii=False)})
        last_error: Exception | None = None
        for _ in range(2):
            try:
                raw = self.client.chat(messages, PLAN_SCHEMA)
                data = json.loads(raw)
                if not isinstance(data, dict) or set(data) != set(PLAN_SCHEMA["required"]):
                    raise ValueError("Planner output has an invalid shape")
                action = data["action"]
                if action != "query":
                    return SQLPlan(action, None, str(data["interpretation"]), list(data["assumptions"]), str(data["message"]))
                validated = self.validator.validate(str(data["sql"]), list(data["parameters"]))
                return SQLPlan("query", validated, str(data["interpretation"]), [str(x) for x in data["assumptions"]], str(data["message"]))
            except (OllamaUnavailable, json.JSONDecodeError, ValueError, SQLValidationError) as exc:
                last_error = exc
                if isinstance(exc, SQLValidationError):
                    repair_detail = str(exc)
                elif isinstance(exc, json.JSONDecodeError):
                    repair_detail = "The response was not valid JSON."
                elif isinstance(exc, ValueError):
                    repair_detail = str(exc)
                else:
                    repair_detail = "The model request was unavailable or timed out."
                messages.append({
                    "role": "system",
                    "content": (
                        "The previous plan was invalid or unsafe. "
                        f"Validation feedback: {repair_detail} "
                        "Repair it using one parameterized SELECT over approved tables only. "
                        "Every string, including Cancer and Normal, must be represented by a ? placeholder and a scalar parameters entry. "
                        "If it cannot be repaired, return clarify or reject."
                    ),
                })
        if isinstance(last_error, SQLValidationError):
            raise SQLValidationError("The generated query did not pass the read-only SQL policy") from last_error
        raise OllamaUnavailable("The model could not produce a usable SQL plan") from last_error
