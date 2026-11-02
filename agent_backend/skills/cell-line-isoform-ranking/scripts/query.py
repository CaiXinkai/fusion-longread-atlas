import argparse, sys
from pathlib import Path
from urllib.parse import quote
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from skill_support import call_data_api, emit
p=argparse.ArgumentParser(); p.add_argument("--cell-line",required=True); p.add_argument("--metric",required=True,choices=("pooled_ffpm","mean_ffpm","max_ffpm","supporting_reads")); p.add_argument("--limit",type=int,default=10); a=p.parse_args()
emit(call_data_api("GET","/api/v1/cell-lines/"+quote(a.cell_line,safe="")+"/isoforms/ranking",query={"metric":a.metric,"limit":a.limit}))
