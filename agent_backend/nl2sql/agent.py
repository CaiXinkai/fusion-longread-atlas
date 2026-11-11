"""Orchestrate NL2SQL planning, safe execution, and grounded answers."""
from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any

from skill_llm import OllamaClient, OllamaUnavailable

from .executor import DataAPISQLExecutor, NL2SQLExecutionError, ReadOnlySQLExecutor
from .planner import NL2SQLPlanner
from .validator import SQLValidationError


LOGGER = logging.getLogger("fusion_nl2sql")
LOGGER.setLevel(logging.INFO)

ANSWER_SYSTEM = """You are the evidence-grounded Fusion Atlas answer composer.
Answer only from the supplied validated SQL result and query interpretation.
State filters, denominator, metric, truncation, and assumptions when relevant.
Never invent omitted rows or clinical meaning. RECONSTRUCTED_FFPM is not TPM, FPKM, or absolute expression.
Absence in tested normal data is not proof of cancer specificity. High-confidence detection is not pathogenicity."""


@dataclass(frozen=True)
class NL2SQLOutcome:
    answer: str
    status: str
    route_source: str = "nl2sql"
    tools_used: list[str] = field(default_factory=lambda: ["nl2sql"])
    evidence: dict[str, Any] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)


class NL2SQLAgent:
    def __init__(self, planner: NL2SQLPlanner, executor: ReadOnlySQLExecutor | DataAPISQLExecutor, client: OllamaClient):
        self.planner = planner
        self.executor = executor
        self.client = client

    @classmethod
    def from_environment(cls) -> "NL2SQLAgent":
        data_api_url = os.getenv("FUSION_DATA_API_URL", "http://127.0.0.1:18100")
        data_api_token = os.getenv("DATA_API_TOKEN", "")
        if not data_api_token:
            raise RuntimeError("DATA_API_TOKEN is required for NL2SQL")
        client = OllamaClient()
        return cls(
            NL2SQLPlanner(client=client),
            DataAPISQLExecutor(data_api_url, data_api_token, float(os.getenv("NL2SQL_TIMEOUT", "30")) + 5),
            client,
        )

    @staticmethod
    def fallback_answer(language: str, interpretation: str, assumptions: list[str], columns: list[str], rows: list[dict[str, Any]], truncated: bool) -> str:
        preview = rows[:20]
        rendered = json.dumps(preview, ensure_ascii=False, default=str, indent=2)
        if language == "zh":
            prefix = "已完成经验证的只读查询，但语言模型综合当前不可用；以下是结构化原始结果，并非完整语义回答。"
            interpretation_text = f"\n查询含义：{interpretation or '未提供'}。"
            assumption_text = f"\n假设：{'；'.join(assumptions)}" if assumptions else ""
            truncation = "\n结果已按安全行数上限截断。" if truncated else ""
            return f"{prefix}{interpretation_text}{assumption_text}\n列：{', '.join(columns)}\n结果：\n{rendered}{truncation}"
        assumption_text = f"\nAssumptions: {'; '.join(assumptions)}" if assumptions else ""
        truncation = "\nThe result was truncated at the safe row limit." if truncated else ""
        return f"The guardrailed NL2SQL query completed. Interpretation: {interpretation or 'not provided'}.{assumption_text}\nColumns: {', '.join(columns)}\nResult:\n{rendered}{truncation}"

    def handle(self, question: str, language: str, history: list[dict[str, str]] | None = None) -> NL2SQLOutcome:
        question_hash = hashlib.sha256(question.encode("utf-8")).hexdigest()[:16]
        try:
            plan = self.planner.plan(question, language, history)
            if plan.action == "clarify":
                return NL2SQLOutcome(plan.message or ("请补充查询口径。" if language == "zh" else "Please clarify the query metric."), "clarify", tools_used=[])
            if plan.action == "reject" or plan.query is None:
                return NL2SQLOutcome(plan.message or ("该请求不允许通过 NL2SQL 执行。" if language == "zh" else "This request is not allowed through NL2SQL."), "rejected", tools_used=[])
            result = self.executor.execute(plan.query)
            payload = {
                "question": question,
                "interpretation": plan.interpretation,
                "assumptions": plan.assumptions,
                "columns": result.columns,
                "rows": result.rows,
                "row_count": result.row_count,
                "truncated": result.truncated,
            }
            try:
                answer = self.client.chat([
                    {"role": "system", "content": ANSWER_SYSTEM},
                    {"role": "user", "content": json.dumps({"requested_language": language, **payload}, ensure_ascii=False, default=str)},
                ])
            except OllamaUnavailable:
                answer = self.fallback_answer(language, plan.interpretation, plan.assumptions, result.columns, result.rows, result.truncated)
            evidence = {
                "execution_status": "completed",
                "query_id": result.query_id,
                "tables": list(plan.query.tables),
                "row_count": result.row_count,
                "truncated": result.truncated,
                "execution_duration_ms": result.duration_ms,
                "interpretation": plan.interpretation,
                "assumptions": plan.assumptions,
                "statistical_plan": plan.statistical_plan,
                "evidence_package": {
                    "sources": [{"source_type": "validated_sql", "tables": list(plan.query.tables), "query_id": result.query_id}],
                    "release_scope": "current_core_atlas",
                    "cross_source": False,
                },
            }
            LOGGER.info("nl2sql=%s", json.dumps({"question_sha256_prefix": question_hash, "query_id": result.query_id, "tables": list(plan.query.tables), "row_count": result.row_count, "truncated": result.truncated, "status": "completed"}, sort_keys=True))
            return NL2SQLOutcome(answer, "completed", evidence=evidence, rows=result.rows)
        except OllamaUnavailable as exc:
            LOGGER.warning("nl2sql_failed question=%s error=%s", question_hash, type(exc).__name__)
            message = (
                "后台语言模型的计算资源当前繁忙或不可用，请稍后重试。"
                if language == "zh" else
                "The language-model compute service is busy or unavailable. Please retry later."
            )
            return NL2SQLOutcome(message, "resource_unavailable", evidence={"execution_status": "failed", "error_code": "MODEL_RESOURCE_UNAVAILABLE"}, rows=[])
        except SQLValidationError as exc:
            LOGGER.warning("nl2sql_failed question=%s error=%s", question_hash, type(exc).__name__)
            message = (
                "生成的查询未通过数据库只读权限与安全策略，未执行任何 SQL。请改用允许的统计字段或缩小查询范围。"
                if language == "zh" else
                "The generated query was denied by the database read-only permission and safety policy; no SQL was executed. Use approved analytical fields or narrow the request."
            )
            return NL2SQLOutcome(message, "permission_denied", evidence={"execution_status": "failed", "error_code": "SQL_POLICY_DENIED"}, rows=[])
        except NL2SQLExecutionError as exc:
            LOGGER.warning("nl2sql_failed question=%s error=%s", question_hash, type(exc).__name__)
            message = (
                "查询已进入只读执行阶段，但数据库服务超时或暂时不可用，请稍后重试。"
                if language == "zh" else
                "The query reached the read-only execution stage, but the database service timed out or is temporarily unavailable. Retry later."
            )
            return NL2SQLOutcome(message, "execution_unavailable", evidence={"execution_status": "failed", "error_code": "DATA_SERVICE_UNAVAILABLE"}, rows=[])

