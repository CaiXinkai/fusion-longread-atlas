"""Run offline validation for the Stage 11 upload and live-test bundle."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parent
MODULES = (
    "test_stage11_e2e.py", "test_stage10_deployment.py", "test_stage9_acceptance.py",
    "test_agent_frontend.py", "test_skill_agent.py", "test_skill_llm.py",
    "test_skill_executor.py", "test_skills.py", "test_nl2sql.py", "data_api.test_api",
    "test_fusion_tools.py", "test_local_llm.py",
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json-report", type=Path)
    args = parser.parse_args()
    started = time.monotonic()
    completed = subprocess.run([sys.executable, "-m", "unittest", *MODULES], cwd=ROOT, check=False)
    report = {
        "stage": 11,
        "profile": "private-e2e-delivery",
        "status": "passed" if completed.returncode == 0 else "failed",
        "exit_code": completed.returncode,
        "duration_ms": round((time.monotonic() - started) * 1000, 2),
        "test_modules": list(MODULES),
        "live_server_test_required_after_upload": True,
        "contains_secrets": False,
    }
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    print(rendered)
    if args.json_report:
        args.json_report.parent.mkdir(parents=True, exist_ok=True)
        args.json_report.write_text(rendered + "\n", encoding="utf-8")
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
