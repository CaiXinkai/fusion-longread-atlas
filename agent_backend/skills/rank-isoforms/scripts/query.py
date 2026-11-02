import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from skill_support import call_data_api, emit

parser = argparse.ArgumentParser()
parser.add_argument("--limit", type=int, default=10)
args = parser.parse_args()

emit(call_data_api("GET", "/api/v1/rankings/isoforms", query={
    "metric": "cancer_cell_lines",
    "limit": args.limit,
}))
