"""Run live, non-destructive end-to-end checks through the private Agent API."""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ALLOWED_BASES = {"http://127.0.0.1:18000", "http://localhost:18000"}
CASES = (
    ("zh_overview", "数据库中有多少个 gene pair、breakpoint 和 isoform？", "zh", {"atlas-overview"}),
    ("en_fusion", "What database evidence is available for EML4-ALK?", "en", {"search-fusions", "gene-pair-details"}),
    ("zh_ffpm", "请解释 RECONSTRUCTED_FFPM，并说明它如何计算。", "zh", {"methodology", "fusion-abundance"}),
    ("en_normal", "What does absence from tested normal data mean?", "en", {"methodology", "normal-evidence"}),
    ("zh_open_nl2sql", "在癌症队列中按测序平台分组，列出样本数和平均 mapping rate，取前5组。", "zh", {"nl2sql"}),
)


def request_json(base: str, path: str, payload: dict | None = None, timeout: float = 240) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = Request(
        base + path, data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
        method="POST" if data is not None else "GET",
    )
    with urlopen(request, timeout=timeout) as response:
        result = json.load(response)
    if not isinstance(result, dict):
        raise RuntimeError("Agent returned a non-object response")
    return result


def run(base: str) -> dict:
    if base not in ALLOWED_BASES:
        raise ValueError("Stage 11 tests may target only the loopback Agent")
    results = []
    try:
        readiness = request_json(base, "/api/ready", timeout=15)
        ready = readiness.get("status") == "ready" and readiness.get("mode") == "skill_agent"
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, RuntimeError, json.JSONDecodeError):
        ready = False
    results.append({"case": "dependencies_ready", "passed": ready})
    if ready:
        for case_id, question, language, expected_skills in CASES:
            started = time.monotonic()
            passed = False
            skill = None
            execution_status = None
            error_code = None
            try:
                response = request_json(base, "/api/chat", {
                    "message": question, "language": language, "history": [],
                })
                skill = response.get("skill")
                evidence = response.get("evidence", {})
                execution_status = evidence.get("execution_status")
                error_code = evidence.get("error_code")
                passed = (
                    response.get("mode") == "skill_agent"
                    and skill in expected_skills
                    and bool(response.get("request_id"))
                    and bool(str(response.get("answer", "")).strip())
                    and execution_status == "completed"
                )
            except (HTTPError, URLError, TimeoutError, OSError, ValueError, RuntimeError, json.JSONDecodeError):
                passed = False
            results.append({
                "case": case_id, "passed": passed, "skill": skill,
                "execution_status": execution_status, "error_code": error_code,
                "duration_ms": round((time.monotonic() - started) * 1000, 2),
            })
    passed = all(item["passed"] for item in results)
    return {
        "stage": 11,
        "profile": "private-live-e2e",
        "status": "passed" if passed else "failed",
        "results": results,
        "questions_or_answers_recorded": False,
        "contains_secrets": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=os.getenv("AGENT_URL", "http://127.0.0.1:18000"))
    parser.add_argument("--json-report", type=Path)
    args = parser.parse_args()
    try:
        report = run(args.base_url.rstrip("/"))
    except ValueError as exc:
        report = {"stage": 11, "status": "failed", "reason": str(exc), "contains_secrets": False}
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    print(rendered)
    if args.json_report:
        args.json_report.parent.mkdir(parents=True, exist_ok=True)
        args.json_report.write_text(rendered + "\n", encoding="utf-8")
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
