#!/usr/bin/env python3
"""Map literature fusions to core IDs and create an auditable review sheet."""
from __future__ import annotations

import argparse, csv, json, re, sqlite3
from collections import defaultdict
from pathlib import Path

NEGATED = re.compile(r"\b(no|not|without|lacking|negative for|absent|absence of|neither|nor|did not|does not|could not)\b", re.I)
UNCERTAIN = re.compile(r"\b(may|might|could|possibly|potentially|likely|questionable|suggest(?:s|ed)?|hypothes\w*)\b", re.I)
METHOD = re.compile(r"\b(detect\w*|assay|PCR|RT-PCR|sequenc\w*|biosensor|probe|diagnos\w*)\b", re.I)


def main() -> int:
    ap=argparse.ArgumentParser(); ap.add_argument("--knowledge-db",type=Path,required=True)
    ap.add_argument("--core-db",type=Path,required=True); ap.add_argument("--review-csv",type=Path,required=True)
    ap.add_argument("--unmatched-tsv",type=Path,required=True); args=ap.parse_args()
    core=sqlite3.connect(args.core_db); kg=sqlite3.connect(args.knowledge_db); kg.row_factory=sqlite3.Row
    pairs=defaultdict(list)
    for gid,left,right in core.execute("SELECT gene_pair_id,upper(left_gene),upper(right_gene) FROM gene_pair"):
        pairs[(left,right)].append(gid)
    records=kg.execute("""SELECT DISTINCT e.label,e.attributes_json,a.article_id,a.doi,a.pmid,a.pmcid,a.title,
      COALESCE(ac.license,a.license) license,r.sentence,r.confidence,r.extractor
      FROM entity e JOIN relation r ON r.subject_id=e.entity_id JOIN article a ON a.article_id=r.article_id
      LEFT JOIN acquisition ac ON ac.article_id=a.article_id WHERE e.entity_type='fusion'""").fetchall()
    review=[]; unmatched=[]; seen=set()
    for r in records:
        attrs=json.loads(r["attributes_json"]); left=str(attrs.get("left_gene","")).upper(); right=str(attrs.get("right_gene","")).upper()
        candidates=pairs.get((left,right),[]); source=r["doi"] or r["pmid"] or r["pmcid"] or r["article_id"]
        key=(candidates[0] if len(candidates)==1 else r["label"],source,r["sentence"])
        if key in seen: continue
        seen.add(key); flags=[]
        if NEGATED.search(r["sentence"]): flags.append("NEGATED")
        if UNCERTAIN.search(r["sentence"]): flags.append("UNCERTAIN")
        if METHOD.search(r["sentence"]): flags.append("METHOD_OR_DIAGNOSTIC")
        if not r["license"]: flags.append("LICENSE_UNKNOWN")
        row={"gene_pair_id":candidates[0] if len(candidates)==1 else "", "fusion_label":r["label"],
             "left_gene":left,"right_gene":right,"source_record_id":source,"doi":r["doi"] or "",
             "title":r["title"],"sentence":r["sentence"],"license":r["license"] or "",
             "extractor_confidence":r["confidence"],"automatic_flags":"|".join(flags),
             "suggested_decision":"REJECT_NEGATED_OR_UNCERTAIN" if set(flags)&{"NEGATED","UNCERTAIN"} else "REVIEW",
             "review_decision":"","review_comment":""}
        (review if len(candidates)==1 else unmatched).append(row)
    fields=list(review[0].keys()) if review else list(unmatched[0].keys())
    args.review_csv.parent.mkdir(parents=True,exist_ok=True)
    with args.review_csv.open("w",encoding="utf-8-sig",newline="") as h:
        w=csv.DictWriter(h,fieldnames=fields,lineterminator="\n"); w.writeheader(); w.writerows(review)
    with args.unmatched_tsv.open("w",encoding="utf-8",newline="") as h:
        w=csv.DictWriter(h,fieldnames=fields,delimiter="\t",lineterminator="\n"); w.writeheader(); w.writerows(unmatched)
    print(f"Reviewable matched mentions: {len(review)}; unmatched mentions: {len(unmatched)}")
    core.close(); kg.close(); return 0

if __name__=="__main__": raise SystemExit(main())
