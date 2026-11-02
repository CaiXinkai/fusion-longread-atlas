"""Run the repeatable internal acceptance suite and optionally write JSON."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parent
MODULES = (
    "test_stage9_acceptance.py", "test_agent_frontend.py", "test_skill_agent.py",
    "test_skill_llm.py", "test_skill_executor.py", "test_skills.py",
    "test_nl2sql.py", "data_api.test_api", "test_fusion_tools.py", "test_local_llm.py",
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json-report", type=Path, help="Write a non-sensitive JSON summary")
    args = parser.parse_args()
    started = time.monotonic()
    command = [sys.executable, "-m", "unittest", *MODULES]
    completed = subprocess.run(command, cwd=ROOT, check=False)
    report = {
        "stage": 9,
        "profile": "private-internal-acceptance",
        "status": "passed" if completed.returncode == 0 else "failed",
        "exit_code": completed.returncode,
        "duration_ms": round((time.monotonic() - started) * 1000, 2),
        "test_modules": list(MODULES),
        "live_model_required": False,
        "contains_secrets": False,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.json_report:
        args.json_report.parent.mkdir(parents=True, exist_ok=True)
        args.json_report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
