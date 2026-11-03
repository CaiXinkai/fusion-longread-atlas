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
path = f"/api/v1/evidence/{args.entity_level}/{quote(args.entity_id, safe='')}"
emit(call_data_api("GET", path))
