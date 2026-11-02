import argparse, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from skill_support import call_data_api, emit
p=argparse.ArgumentParser(); p.add_argument("--entity-level",required=True,choices=("gene_pair","breakpoint","isoform")); p.add_argument("--metric",required=True,choices=("cancer_cell_lines","cancer_samples","supporting_reads")); p.add_argument("--limit",type=int,default=10); a=p.parse_args()
emit(call_data_api("GET","/api/v1/rankings/entities",query={"entity_level":a.entity_level,"metric":a.metric,"limit":a.limit}))
