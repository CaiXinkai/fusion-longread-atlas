import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from skill_support import call_data_api, emit

parser = argparse.ArgumentParser()
parser.add_argument("--topic", required=True, choices=("overview", "normal", "sequence", "confidence", "ffpm"))
args = parser.parse_args()
emit(call_data_api("GET", f"/api/v1/methodology/{args.topic}"))
