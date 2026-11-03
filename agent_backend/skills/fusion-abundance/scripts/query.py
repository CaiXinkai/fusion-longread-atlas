import argparse
import sys
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from skill_support import call_data_api, emit

parser = argparse.ArgumentParser()
parser.add_argument("--entity-level", required=True, choices=("gene_pair", "breakpoint", "isoform"))
parser.add_argument("--entity-id", required=True)
args = parser.parse_args()
prefix = {"gene_pair": "fusions", "breakpoint": "breakpoints", "isoform": "isoforms"}[args.entity_level]
result = call_data_api("GET", f"/api/v1/{prefix}/" + quote(args.entity_id, safe=""))
result["data"] = {
    "entity_level": args.entity_level,
    "entity_id": args.entity_id,
    "observations": result["data"].get("observations", []),
}
emit(result)
