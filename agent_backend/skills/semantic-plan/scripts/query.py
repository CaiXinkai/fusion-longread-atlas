#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from skill_support import DataApiError, call_data_api, emit

parser = argparse.ArgumentParser()
parser.add_argument("--plan-json", required=True)
args = parser.parse_args()

try:
    plan = json.loads(args.plan_json)
except json.JSONDecodeError as exc:
    raise SystemExit("plan_json must be one valid JSON object") from exc
if not isinstance(plan, dict):
    raise SystemExit("plan_json must be an object")

try:
    emit(call_data_api("POST", "/api/v1/semantic-plan", body=plan))
except DataApiError as exc:
    # Return a valid bounded observation so the planner receives the reviewed
    # error code and may repair once.  Do not turn an invalid plan into a
    # generic execution failure that hides the actionable field information.
    emit({
        "meta": {"execution": "semantic_plan_validation_failed", "error_code": exc.code},
        "data": {"validation_error": {"code": exc.code, "message": str(exc), **exc.details}},
    })
