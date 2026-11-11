"""Structured local-LLM planner for guardrailed NL2SQL."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from skill_llm import OllamaClient, OllamaUnavailable

from .catalog import METRIC_DEFINITIONS, STATISTICAL_FIELDS, TRUSTED_VIEWS, planner_catalog
from .validator import SQLValidationError, SQLValidator, ValidatedSQL


@dataclass(frozen=True)
class SQLPlan:
    action: str
    query: ValidatedSQL | None
    interpretation: str
    assumptions: list[str]
    message: str
    statistical_plan: dict[str, Any]


STATISTICAL_SYSTEM = """You are the private Fusion Atlas statistical-planning stage.
Before any SQL can be generated, translate the question into an auditable statistics plan.
Choose a trusted view, entity level, explicit filters, groupings, metrics, denominator and assumptions.
For observation statistics, default to the Cancer cohort unless the user explicitly asks for Normal or both cohorts.
Use distinct normalized entity IDs, distinct sample IDs and distinct non-empty cell-line names as defined by the catalog.
If an essential metric, denominator, cohort, entity level or comparison scope is unclear, action=clarify.
If the request is unrelated, requests clinical advice, database writes, secrets, paths, or forbidden data, action=reject.
Do not emit SQL at this stage. Return only the requested JSON object."""

SQL_SYSTEM = """You are the private Fusion Atlas SQL compiler.
Generate one analytical SQLite SELECT query only from the supplied approved schema and already validated statistical plan.
The SQL must implement the accepted entity level, filters, grouping, metrics, denominator and default cohort exactly; do not add assumptions.
Never use SELECT *, PRAGMA, ATTACH, file functions, writes, DDL, multiple statements, comments, or string interpolation.
Use ? placeholders for every string value, including fixed cohort values such as Cancer or Normal, and return those scalar values in parameters in placeholder order. Never place a quoted string literal in SQL.
Prefer explicit columns, explicit JOIN conditions, cohort denominators, and LIMIT-compatible results.
Correct 'expression' to RECONSTRUCTED_FFPM when that is what the database can support.
Return only the requested JSON object."""


STATISTICAL_PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["query", "clarify", "reject"]},
        "trusted_views": {"type": "array", "items": {"type": "string"}},
        "entity_level": {"type": "string"},
        "filters": {"type": "array", "items": {"type": "string"}},
        "group_by": {"type": "array", "items": {"type": "string"}},
        "metrics": {"type": "array", "items": {"type": "string"}},
        "denominator": {"type": "string"},
        "assumptions": {"type": "array", "items": {"type": "string"}},
        "message": {"type": "string"},
    },
    "required": ["action", "trusted_views", "entity_level", "filters", "group_by", "metrics", "denominator", "assumptions", "message"],
    "additionalProperties": False,
}


PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "sql": {"type": "string"},
        "parameters": {"type": "array", "items": {"type": ["string", "number", "integer", "boolean", "null"]}},
        "interpretation": {"type": "string"},
    },
    "required": ["sql", "parameters", "interpretation"],
    "additionalProperties": False,
}


class NL2SQLPlanner:
    def __init__(self, client: OllamaClient | None = None, validator: SQLValidator | None = None):
        self.client = client or OllamaClient()
        self.validator = validator or SQLValidator()

    @staticmethod
    def _validate_statistics_plan(data: Any) -> dict[str, Any]:
        if not isinstance(data, dict) or set(data) != set(STATISTICAL_PLAN_SCHEMA["required"]):
            raise ValueError("Statistical plan has an invalid shape")
        action = data["action"]
        if action not in {"query", "clarify", "reject"}:
            raise ValueError("Statistical plan action is invalid")
        plan = {
            "trusted_views": [str(item) for item in data["trusted_views"]],
            "entity_level": str(data["entity_level"]),
            "filters": [str(item) for item in data["filters"]],
            "group_by": [str(item) for item in data["group_by"]],
            "metrics": [str(item) for item in data["metrics"]],
            "denominator": str(data["denominator"]),
            "assumptions": [str(item) for item in data["assumptions"]],
            "message": str(data["message"]),
        }
        if action != "query":
            return {"action": action, **plan}
        if plan["entity_level"] not in STATISTICAL_FIELDS:
            raise ValueError("Statistical plan has an unsupported entity level")
        if not plan["trusted_views"] or any(item not in TRUSTED_VIEWS for item in plan["trusted_views"]):
            raise ValueError("Statistical plan has an unsupported trusted view")
        for view_name in plan["trusted_views"]:
            view_level = TRUSTED_VIEWS[view_name].get("entity_level")
            if view_level is not None and view_level != plan["entity_level"]:
                raise ValueError("Statistical plan view does not match its entity level")
        if not plan["metrics"] or any(item not in METRIC_DEFINITIONS for item in plan["metrics"]):
            raise ValueError("Statistical plan has an unsupported metric")
        fields = STATISTICAL_FIELDS[plan["entity_level"]]
        if len(plan["group_by"]) > 2 or any(item not in fields for item in plan["group_by"]):
            raise ValueError("Statistical plan has an unsupported grouping")
        if len(plan["filters"]) > 6 or any("=" not in item or item.split("=", 1)[0] not in fields for item in plan["filters"]):
            raise ValueError("Statistical plan has an unsupported filter")
        if not any(item.startswith("cohort=") for item in plan["filters"]):
            plan["filters"].append("cohort=Cancer")
            plan["assumptions"].append("Default observation cohort: Cancer")
        if not plan["denominator"].strip():
            raise ValueError("Statistical plan is missing a denominator")
        return {"action": action, **plan}

    def _statistics_plan(self, question: str, language: str, history: list[dict[str, str]] | None) -> dict[str, Any]:
        messages = [{"role": "system", "content": STATISTICAL_SYSTEM}]
        for item in (history or [])[-4:]:
            if item.get("role") in {"user", "assistant"}:
                messages.append({"role": item["role"], "content": str(item.get("content", ""))[:1500]})
        messages.append({"role": "user", "content": json.dumps({
            "language": language,
            "question": question,
            "approved_catalog": planner_catalog(),
        }, ensure_ascii=False)})
        last_error: Exception | None = None
        for _ in range(2):
            try:
                raw = self.client.chat(messages, STATISTICAL_PLAN_SCHEMA)
                data = json.loads(raw)
                return self._validate_statistics_plan(data)
            except (OllamaUnavailable, json.JSONDecodeError, ValueError, SQLValidationError) as exc:
                last_error = exc
                repair_detail = "The response was not valid JSON." if isinstance(exc, json.JSONDecodeError) else str(exc)
                messages.append({
                    "role": "system",
                    "content": (
                        "The previous statistical plan was invalid or unsafe. "
                        f"Validation feedback: {repair_detail} "
                        "Repair the structured plan using only approved views, fields and metrics. "
                        "If it cannot be repaired, return clarify or reject."
                    ),
                })
        raise OllamaUnavailable("The model could not produce a usable statistical plan") from last_error

    def plan(self, question: str, language: str, history: list[dict[str, str]] | None = None) -> SQLPlan:
        statistical_plan = self._statistics_plan(question, language, history)
        action = statistical_plan["action"]
        if action != "query":
            return SQLPlan(action, None, "", statistical_plan["assumptions"], statistical_plan["message"], statistical_plan)
        messages = [
            {"role": "system", "content": SQL_SYSTEM},
            {"role": "user", "content": json.dumps({
                "language": language, "question": question, "validated_statistical_plan": statistical_plan,
                "approved_catalog": planner_catalog(),
                "execution_limits": {"max_rows": 100, "max_joins": 6, "single_statement": True},
            }, ensure_ascii=False)},
        ]
        last_error: Exception | None = None
        for _ in range(2):
            try:
                data = json.loads(self.client.chat(messages, PLAN_SCHEMA))
                if not isinstance(data, dict) or set(data) != set(PLAN_SCHEMA["required"]):
                    raise ValueError("SQL compiler output has an invalid shape")
                validated = self.validator.validate(str(data["sql"]), list(data["parameters"]))
                return SQLPlan("query", validated, str(data["interpretation"]), statistical_plan["assumptions"], "", statistical_plan)
            except (OllamaUnavailable, json.JSONDecodeError, ValueError, SQLValidationError) as exc:
                last_error = exc
                repair_detail = "The response was not valid JSON." if isinstance(exc, json.JSONDecodeError) else str(exc)
                messages.append({"role": "system", "content": (
                    "The SQL compiler output was invalid or unsafe. "
                    f"Validation feedback: {repair_detail} Repair one parameterized SELECT that implements the validated statistical plan exactly."
                )})
        if isinstance(last_error, SQLValidationError):
            raise SQLValidationError("The compiled query did not pass the read-only SQL policy") from last_error
        raise OllamaUnavailable("The model could not compile the validated statistical plan") from last_error

