"""One-turn Agent loop connecting Skill routing, safe execution, and answers."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

from skill_executor import SkillExecutionError, SkillExecutor, SkillRegistry
from skill_llm import SkillModel, SkillPlan, out_of_scope_answer
from nl2sql import NL2SQLAgent
from research_orchestrator import ResearchOrchestrator, synthesize_research_execution
from research_planner import ResearchPlanner, clarification_for_question


LOGGER = logging.getLogger("fusion_skill_agent")
LOGGER.setLevel(logging.INFO)
MAX_TOOL_CALLS_PER_TURN = 4


@dataclass
class AgentTurn:
    answer: str
    request_id: str
    skill: str | None = None
    tools_used: list[str] = field(default_factory=list)
    citations: list[dict[str, str]] = field(default_factory=list)
    route_source: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)


def data_is_empty(output: dict[str, Any]) -> bool:
    data = output.get("data")
    return data is None or data == [] or data == {}


def citations_from_output(output: dict[str, Any]) -> list[dict[str, str]]:
    found: list[tuple[str, str]] = []

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            doi = value.get("doi")
            pmid = value.get("pmid")
            if doi:
                found.append((f"DOI {doi}", f"https://doi.org/{quote(str(doi), safe='/:') }"))
            elif pmid:
                found.append((f"PMID {pmid}", f"https://pubmed.ncbi.nlm.nih.gov/{quote(str(pmid), safe='')}/"))
            pair_id = value.get("gene_pair_id")
            if pair_id:
                label = value.get("fusion_name") or pair_id
                found.append((str(label), f"fusion.html?id={quote(str(pair_id), safe='')}"))
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(output.get("data"))
    seen: set[str] = set()
    citations = []
    for label, url in found:
        if url not in seen:
            citations.append({"label": label, "url": url})
            seen.add(url)
        if len(citations) >= 8:
            break
    return citations


def safe_execution_error(language: str, error: SkillExecutionError) -> str:
    zh = {
        "EXECUTION_TIMEOUT": "查询超过允许时间，已安全终止。请缩小查询范围后重试。",
        "OUTPUT_LIMIT_EXCEEDED": "查询结果超过安全输出上限，请缩小查询范围。",
        "INVALID_PARAMETERS": "模型生成的查询参数未通过安全校验，请换一种更明确的问法。",
        "DANGEROUS_PARAMETER": "查询包含不允许的参数，已被安全策略拒绝。",
        "SCRIPT_FAILED": "受控查询工具执行失败，数据库未被修改。",
        "INVALID_OUTPUT": "查询工具返回了无法验证的结果，已停止生成回答。",
        "SKILL_NOT_ALLOWED": "请求的查询能力不在服务器白名单中。",
    }
    en = {
        "EXECUTION_TIMEOUT": "The query exceeded its time limit and was terminated safely. Narrow the query and retry.",
        "OUTPUT_LIMIT_EXCEEDED": "The result exceeded the safe output limit. Narrow the query.",
        "INVALID_PARAMETERS": "The generated query parameters failed validation. Please ask a more specific question.",
        "DANGEROUS_PARAMETER": "The query contained a disallowed parameter and was rejected.",
        "SCRIPT_FAILED": "The controlled query tool failed. The database was not modified.",
        "INVALID_OUTPUT": "The tool returned an unverifiable result, so answer generation was stopped.",
        "SKILL_NOT_ALLOWED": "The requested capability is not in the server allowlist.",
    }
    messages = zh if language == "zh" else en
    return messages.get(error.code, "查询未能安全完成。" if language == "zh" else "The query could not be completed safely.")


class SkillAgent:
    def __init__(self, registry: SkillRegistry, executor: SkillExecutor, model: SkillModel, nl2sql: NL2SQLAgent | None = None):
        self.registry = registry
        self.executor = executor
        self.model = model
        self.nl2sql = nl2sql
        self.research_planner = ResearchPlanner(registry)
        self.research_orchestrator = ResearchOrchestrator(executor)

    @classmethod
    def from_default_configuration(cls, skills_root: str | Path) -> "SkillAgent":
        registry = SkillRegistry(skills_root)
        enabled = os.getenv("NL2SQL_ENABLED", "").lower() in {"1", "true", "yes"}
        nl2sql = NL2SQLAgent.from_environment() if enabled else None
        return cls(registry, SkillExecutor(registry), SkillModel(registry), nl2sql)

    def handle(
        self,
        message: str,
        language: str,
        history: list[dict[str, str]] | None = None,
        request_id: str | None = None,
    ) -> AgentTurn:
        request_id = request_id or str(uuid.uuid4())
        started = time.monotonic()
        question_hash = hashlib.sha256(message.encode("utf-8")).hexdigest()[:16]
        skill_name: str | None = None
        status = "failed"
        route_source = ""
        try:
            clarification = clarification_for_question(message, language)
            if clarification:
                status = "clarification_required"
                route_source = "deterministic-clarification"
                return AgentTurn(
                    answer=clarification, request_id=request_id,
                    route_source=route_source,
                    evidence={"clarification_required": True},
                )
            research_enabled = os.getenv("RESEARCH_ORCHESTRATOR_ENABLED", "true").lower() in {"1", "true", "yes", "on"}
            research_plan = self.research_planner.plan(message) if research_enabled else None
            if research_plan is not None:
                route_source = research_plan.source
                research = self.research_orchestrator.execute(research_plan, request_id)
                skill_name = "research-orchestrator"
                status = "completed"
                merged = {"data": {name: payload.get("data") for name, payload in research.outputs.items()}}
                releases = [
                    payload.get("meta", {}).get("data_release")
                    for payload in research.outputs.values()
                    if payload.get("meta", {}).get("data_release")
                ]
                return AgentTurn(
                    answer=synthesize_research_execution(research, language),
                    request_id=request_id,
                    skill=skill_name,
                    tools_used=[step.skill for step in research_plan.steps],
                    citations=citations_from_output(merged),
                    route_source=route_source,
                    evidence={
                        "research_plan": {
                            "intent": research_plan.intent,
                            "entity_type": research_plan.entity_type,
                            "entity_id": research_plan.entity_id,
                            "steps": [
                                {"skill": step.skill, "purpose": step.purpose}
                                for step in research_plan.steps
                            ],
                        },
                        "data_releases": releases,
                        "execution_status": "completed",
                        "tool_executions": [record.public_dict() for record in research.records],
                    },
                )
            plan = self.model.plan(message, language, history)
            skill_name = plan.skill
            route_source = plan.source
            if plan.skill is None:
                if self.nl2sql is not None:
                    outcome = self.nl2sql.handle(message, language, history)
                    skill_name = "nl2sql" if outcome.tools_used else None
                    route_source = outcome.route_source
                    status = outcome.status
                    return AgentTurn(
                        answer=outcome.answer,
                        request_id=request_id,
                        skill=skill_name,
                        tools_used=outcome.tools_used,
                        citations=citations_from_output({"data": outcome.rows}),
                        route_source=outcome.route_source,
                        evidence=outcome.evidence,
                    )
                status = "out_of_scope"
                return AgentTurn(
                    answer=out_of_scope_answer(language), request_id=request_id,
                    route_source=plan.source,
                )
            execution = self.executor.execute(
                plan.skill,
                plan.arguments,
                execution_id=f"{request_id}-call-1",
            )
            if data_is_empty(execution.output):
                execution.output.setdefault("meta", {})["empty_result"] = True
            answer = self.model.answer(message, language, plan, execution.output, history)
            status = "completed"
            result_meta = execution.output.get("meta", {})
            return AgentTurn(
                answer=answer,
                request_id=request_id,
                skill=plan.skill,
                tools_used=[plan.skill],
                citations=citations_from_output(execution.output),
                route_source=plan.source,
                evidence={
                    "data_release": result_meta.get("data_release"),
                    "evidence_limits": result_meta.get("evidence_limits", []),
                    "query_scope": {
                        key: result_meta[key] for key in (
                            "entity_level", "queried_cancer", "queried_cell_line",
                            "requested_cell_lines", "scope", "ranking",
                        ) if key in result_meta
                    },
                    "empty_result": bool(result_meta.get("empty_result", False)),
                    "execution_status": execution.record.status,
                    "execution_duration_ms": execution.record.duration_ms,
                    "output_bytes": execution.record.output_bytes,
                },
            )
        except SkillExecutionError as exc:
            status = exc.code.lower()
            return AgentTurn(
                answer=safe_execution_error(language, exc),
                request_id=request_id,
                skill=skill_name,
                tools_used=[skill_name] if skill_name else [],
                route_source=route_source,
                evidence={
                    "execution_status": "failed",
                    "error_code": exc.code,
                },
            )
        finally:
            LOGGER.info("agent_turn=%s", json.dumps({
                "request_id": request_id,
                "question_sha256_prefix": question_hash,
                "language": language,
                "skill": skill_name,
                "route_source": route_source,
                "status": status,
                "duration_ms": round((time.monotonic() - started) * 1000, 2),
                "max_tool_calls": MAX_TOOL_CALLS_PER_TURN,
            }, sort_keys=True))
