#!/usr/bin/env python3
"""Export only human-approved review rows to the core annotation TSV schema."""
from __future__ import annotations
import argparse,csv,json
from pathlib import Path

KEEP={"KEEP_AFFIRMED","KEEP_BACKGROUND","KEEP_METHOD","AUTO_KEEP_MENTION"}
def main()->int:
    ap=argparse.ArgumentParser(); ap.add_argument("--review-csv",type=Path,required=True); ap.add_argument("--output",type=Path,required=True)
    ap.add_argument("--auto-filter",action="store_true",help="Keep unreviewed rows unless NEGATED/UNCERTAIN; human decisions still take precedence")
    args=ap.parse_args()
    with args.review_csv.open(encoding="utf-8-sig",newline="") as h: rows=list(csv.DictReader(h))
    out=[]
    for r in rows:
        decision=r.get("review_decision","").strip().upper()
        if not decision and args.auto_filter:
            flags=set(filter(None,r.get("automatic_flags","").split("|")))
            decision="AUTO_REJECT_NEGATED_OR_UNCERTAIN" if flags&{"NEGATED","UNCERTAIN"} else "AUTO_KEEP_MENTION"
        if decision not in KEEP: continue
        if not r.get("gene_pair_id"): raise ValueError("Approved row has no core gene_pair_id")
        evidence={k:r.get(k,"") for k in ("fusion_label","left_gene","right_gene","doi","title","sentence","license","extractor_confidence","automatic_flags","review_comment")}
        evidence["review_decision"]=decision
        out.append({"entity_type":"gene_pair","entity_id":r["gene_pair_id"],"annotation_type":"LITERATURE_MENTION",
                    "annotation_value":json.dumps(evidence,ensure_ascii=False,sort_keys=True),"evidence_level":"REPORTED",
                    "source_record_id":r["source_record_id"]})
    fields=["entity_type","entity_id","annotation_type","annotation_value","evidence_level","source_record_id"]
    with args.output.open("w",encoding="utf-8",newline="") as h:
        w=csv.DictWriter(h,fieldnames=fields,delimiter="\t",lineterminator="\n"); w.writeheader(); w.writerows(out)
    mode = "automatic negation/uncertainty filtering" if args.auto_filter else "human review decisions"
    print(f"Exported {len(out)} annotations from {len(rows)} review rows using {mode}")
    if not out: raise ValueError("No KEEP_* review decisions were found")
    return 0
if __name__=="__main__": raise SystemExit(main())
