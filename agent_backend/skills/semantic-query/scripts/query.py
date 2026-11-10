#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from skill_support import call_data_api, emit

# The newest-literature operation can cold-scan the persistent daily index on
# shared storage. Keep this timeout below the reviewed 90-second Skill cap,
# without changing request limits for unrelated Skills.
os.environ.setdefault("SKILL_API_TIMEOUT", "75")

parser = argparse.ArgumentParser()
parser.add_argument("--operation", action="append", dest="operations", required=True)
args = parser.parse_args()
emit(call_data_api("POST", "/api/v1/semantic-query", body={"operations": args.operations}))
