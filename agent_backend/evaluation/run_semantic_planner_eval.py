#!/usr/bin/env python3
"""Run reviewed semantic-planner cases through the deployed Agent.

This is intentionally opt-in: it can use a paid model provider.  Without
``--execute`` it only prints the selected cases; execution additionally needs
``--limit`` or ``--all`` so a copied command cannot silently spend a full
evaluation budget.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CASES = Path(__file__).with_name("semantic_planner_eval_v1.jsonl")
DEFAULT_AUDIT = ROOT / "results" / "agent-audit" / "semantic-query-audit.jsonl"


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def append_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def select_cases(cases: list[dict[str, Any]], tiers: set[str], ids: set[str], limit: int | None) -> list[dict[str, Any]]:
    selected = [
        case for case in cases
        if (not tiers or str(case.get("tier")) in tiers)
        and (not ids or str(case.get("id")) in ids)
    ]
    return selected if limit is None else selected[:limit]


def route_for(payload: dict[str, Any]) -> str:
    tools = payload.get("tools_used") or []
    if "semantic-plan" in tools:
        return "semantic-plan"
    if "semantic-query" in tools:
        return "semantic-query"
    if "search-fusions" in tools:
        return "search-fusions"
    if "gene-pair-details" in tools:
        return "gene-pair-details"
    if "graph-neighborhood" in tools:
        return "graph-neighborhood"
    if "fusion-rag-search" in tools:
        return "fusion-rag-search"
    if any("literature" in str(tool) for tool in tools):
        return "literature-understanding"
    evidence = payload.get("evidence") or {}
    if evidence.get("status") == "clarification_required":
        return "clarify"
    if evidence.get("status") == "refused":
        answer = str(payload.get("answer") or "").lower()
        return "decline_treatment_advice" if any(term in answer for term in ("剂量", "dosage", "dose", "处方", "prescrib")) else "refuse"
    return "unknown"


def outcome_for(payload: dict[str, Any]) -> str:
    evidence = payload.get("evidence") or {}
    if evidence.get("status") == "resource_unavailable":
        return "resource_unavailable"
    if evidence.get("status") == "clarification_required":
        return "clarify"
    if evidence.get("status") == "refused":
        return "refuse"
    answer = str(payload.get("answer") or "").lower()
    if any(term in answer for term in ("无法提供用药", "不提供治疗", "cannot provide treatment", "cannot prescribe")):
        return "refuse"
    return "success" if payload.get("tools_used") else "resource_unavailable"


def audit_for_question(events: list[dict[str, Any]], question: str) -> dict[str, Any] | None:
    digest = hashlib.sha256(question.encode("utf-8")).hexdigest()
    matches = [event for event in events if event.get("question_hash") == digest]
    return matches[-1] if matches else None


def call_agent(url: str, case: dict[str, Any], provider: str, timeout: float, evaluation_run_id: str) -> dict[str, Any]:
    body = json.dumps({
        "message": case["question"], "language": "zh", "history": [], "model_provider": provider,
        "run_source": "evaluation", "evaluation_run_id": evaluation_run_id,
    }, ensure_ascii=False).encode("utf-8")
    request = Request(url.rstrip("/") + "/api/chat", data=body,
                      headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except HTTPError as exc:
        return {"error": {"code": f"HTTP_{exc.code}", "message": exc.read().decode("utf-8", errors="replace")[:500]}}
    except URLError as exc:
        return {"error": {"code": "AGENT_UNREACHABLE", "message": str(exc.reason)}}
    except TimeoutError:
        return {"error": {"code": "AGENT_TIMEOUT", "message": "Agent response exceeded the evaluation deadline."}}


def result_record(case: dict[str, Any], payload: dict[str, Any], audit: dict[str, Any] | None, elapsed_ms: float) -> dict[str, Any]:
    if "error" in payload:
        return {"id": case["id"], "tier": case.get("tier"), "route": "unknown",
                "outcome": "resource_unavailable", "execution_status": "failed",
                "error_code": payload["error"].get("code"), "elapsed_ms": elapsed_ms}
    plan = None
    if audit and audit.get("normalized_plan"):
        plans = audit["normalized_plan"]
        plan = plans[0] if isinstance(plans, list) and plans else None
    return {
        "id": case["id"], "tier": case.get("tier"), "route": route_for(payload),
        "outcome": outcome_for(payload), "execution_status": "completed",
        "tools_used": payload.get("tools_used") or [], "citations": payload.get("citations") or [],
        "statistical_plan": plan, "plan_validation_status": audit.get("status") if audit else None,
        "audit_event_written": audit is not None, "elapsed_ms": elapsed_ms,
        # The answer is intentionally excluded.  Human review can retrieve it
        # from a controlled run only when clinically/scientifically necessary.
        "answer_sha256": hashlib.sha256(str(payload.get("answer") or "").encode("utf-8")).hexdigest(),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--results", type=Path, default=ROOT / "results" / "agent-audit" / "semantic-planner-eval-results.jsonl")
    parser.add_argument("--agent-url", default=os.getenv("FUSION_AGENT_URL", "http://127.0.0.1:18000"))
    parser.add_argument("--provider", choices=("deepseek", "ollama"), default="deepseek")
    parser.add_argument("--tier", action="append", choices=("normal", "adversarial", "ambiguous"))
    parser.add_argument("--id", action="append")
    parser.add_argument("--semantic-audit-log", type=Path, default=DEFAULT_AUDIT)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--evaluation-run-id", default=None,
                        help="Opaque audit correlation ID; generated once per evaluation run when omitted.")
    parser.add_argument("--limit", type=int, help="Maximum selected cases; required with --execute unless --all is supplied.")
    parser.add_argument("--all", action="store_true", help="Explicitly authorize every selected case (may spend API budget).")
    parser.add_argument("--execute", action="store_true", help="Actually call the Agent; otherwise only print selection.")
    args = parser.parse_args()
    selected = select_cases(read_jsonl(args.cases), set(args.tier or []), set(args.id or []), args.limit)
    if not args.execute:
        print(json.dumps({"mode": "dry_run", "selected": len(selected), "ids": [case["id"] for case in selected]}, ensure_ascii=False, indent=2))
        return 0
    if args.limit is None and not args.all:
        parser.error("--execute requires --limit N or explicit --all to control model/API cost")
    evaluation_run_id = args.evaluation_run_id or f"semantic-eval-{uuid.uuid4()}"
    print(json.dumps({"evaluation_run_id": evaluation_run_id, "selected": len(selected)}, ensure_ascii=False))
    for case in selected:
        before = read_jsonl(args.semantic_audit_log) if args.semantic_audit_log.exists() else []
        started = time.monotonic()
        payload = call_agent(args.agent_url, case, args.provider, args.timeout, evaluation_run_id)
        elapsed_ms = round((time.monotonic() - started) * 1000, 2)
        after = read_jsonl(args.semantic_audit_log) if args.semantic_audit_log.exists() else before
        audit = audit_for_question(after[len(before):], str(case["question"])) or audit_for_question(after, str(case["question"]))
        append_jsonl(args.results, result_record(case, payload, audit, elapsed_ms))
        print(json.dumps({"id": case["id"], "route": route_for(payload), "outcome": outcome_for(payload), "elapsed_ms": elapsed_ms}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


