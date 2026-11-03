import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from skill_support import call_data_api, emit

parser = argparse.ArgumentParser()
parser.add_argument("--entity-level", required=True)
parser.add_argument("--group-by", action="append", default=[])
parser.add_argument("--metric", action="append", dest="metrics", default=[])
parser.add_argument("--filter", action="append", dest="filters", default=[])
parser.add_argument("--limit", type=int, default=20)
args = parser.parse_args()
filters = {}
for item in args.filters:
    if "=" not in item:
        raise SystemExit("Each filter must use key=value")
    key, value = item.split("=", 1)
    filters[key] = value
emit(call_data_api("POST", "/api/v1/analytics/aggregate", body={
    "entity_level": args.entity_level,
    "group_by": args.group_by,
    "metrics": args.metrics,
    "filters": filters,
    "limit": args.limit,
}))
