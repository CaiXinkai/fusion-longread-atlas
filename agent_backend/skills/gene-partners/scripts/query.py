import argparse, sys
from pathlib import Path
from urllib.parse import quote
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from skill_support import call_data_api, emit
p=argparse.ArgumentParser(); p.add_argument("--gene",required=True); p.add_argument("--limit",type=int,default=25); a=p.parse_args()
emit(call_data_api("GET","/api/v1/genes/"+quote(a.gene,safe="")+"/partners",query={"limit":a.limit}))
