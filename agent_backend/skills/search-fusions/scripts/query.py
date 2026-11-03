import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from skill_support import call_data_api, emit

parser = argparse.ArgumentParser()
parser.add_argument("--query", default="")
parser.add_argument("--cancer", default="")
parser.add_argument("--min-cell-lines", type=int, default=0)
parser.add_argument("--normal-status")
parser.add_argument("--limit", type=int, default=10)
parser.add_argument("--offset", type=int, default=0)
args = parser.parse_args()
emit(call_data_api("GET", "/api/v1/fusions", query={
    "query": args.query, "cancer": args.cancer, "min_cell_lines": args.min_cell_lines,
    "normal_status": args.normal_status, "limit": args.limit, "offset": args.offset,
}))
