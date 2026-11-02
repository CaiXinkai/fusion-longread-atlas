import argparse, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from skill_support import call_data_api, emit
p=argparse.ArgumentParser(); p.add_argument("--cancer",default=""); p.add_argument("--limit",type=int,default=20); a=p.parse_args()
emit(call_data_api("GET","/api/v1/landscape/cancers",query={"cancer":a.cancer,"limit":a.limit}))
