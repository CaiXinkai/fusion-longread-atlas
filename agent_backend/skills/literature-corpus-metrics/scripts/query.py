#!/usr/bin/env python3
from __future__ import annotations
import argparse
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from skill_support import call_data_api, emit
parser = argparse.ArgumentParser()
parser.add_argument("--date-from")
parser.add_argument("--date-to")
args = parser.parse_args()
emit(call_data_api("GET", "/api/v1/literature/corpus-metrics", query={"date_from": args.date_from, "date_to": args.date_to}))
