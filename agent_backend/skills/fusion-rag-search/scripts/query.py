#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from skill_support import call_data_api, emit

parser = argparse.ArgumentParser()
parser.add_argument("--query", required=True)
parser.add_argument("--gene-pair-id")
parser.add_argument("--top-k", type=int, default=10)
args = parser.parse_args()
emit(call_data_api("POST", "/api/v1/rag/search", body={
    "query": args.query, "gene_pair_id": args.gene_pair_id, "top_k": args.top_k,
}))
