import argparse
import sys
from pathlib import Path
from urllib.parse import quote, urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from skill_support import call_data_api, emit

parser = argparse.ArgumentParser()
parser.add_argument("--cancer", required=True)
parser.add_argument("--limit", type=int, default=10)
args = parser.parse_args()
path = f"/api/v1/research/cancers/{quote(args.cancer, safe='')}/context?{urlencode({'limit': args.limit})}"
emit(call_data_api("GET", path))
