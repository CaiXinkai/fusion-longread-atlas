import argparse
import sys
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from skill_support import call_data_api, emit

parser = argparse.ArgumentParser()
parser.add_argument("--gene-pair-id", required=True)
parser.add_argument("--evidence-types", default="")
parser.add_argument("--polarity", default=None)
parser.add_argument("--limit", type=int, default=25)
args = parser.parse_args()
emit(call_data_api(
    "GET", f"/api/v1/literature-claims/{quote(args.gene_pair_id, safe='')}",
    query={"evidence_types": args.evidence_types, "polarity": args.polarity, "limit": args.limit},
))
