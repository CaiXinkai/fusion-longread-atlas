import argparse
import sys
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from skill_support import call_data_api, emit

parser = argparse.ArgumentParser()
parser.add_argument("--gene-pair-id", required=True)
args = parser.parse_args()
emit(call_data_api("GET", f"/api/v1/research/gene-pairs/{quote(args.gene_pair_id, safe='')}/brief"))
