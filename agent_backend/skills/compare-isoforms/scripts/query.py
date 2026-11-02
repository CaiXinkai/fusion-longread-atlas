import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from skill_support import call_data_api, emit

parser = argparse.ArgumentParser()
parser.add_argument("--isoform-id", action="append", dest="isoform_ids", required=True)
args = parser.parse_args()
emit(call_data_api("POST", "/api/v1/isoforms/compare", body={"isoform_ids": args.isoform_ids}))
