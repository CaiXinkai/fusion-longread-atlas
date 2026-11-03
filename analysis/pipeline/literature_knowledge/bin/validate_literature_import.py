#!/usr/bin/env python3
from __future__ import annotations
import argparse,json,sqlite3
from pathlib import Path
def main()->int:
    ap=argparse.ArgumentParser(); ap.add_argument("--database",type=Path,required=True); ap.add_argument("--source-id",required=True); ap.add_argument("--output",type=Path,required=True); args=ap.parse_args()
    db=sqlite3.connect(args.database); errors=[]
    integrity=db.execute("PRAGMA integrity_check").fetchone()[0]
    if integrity!="ok": errors.append(f"integrity: {integrity}")
    fk=db.execute("PRAGMA foreign_key_check").fetchall()
    if fk: errors.append(f"foreign key violations: {len(fk)}")
    source=db.execute("SELECT COUNT(*) FROM annotation_source WHERE source_id=?",(args.source_id,)).fetchone()[0]
    annotations=db.execute("SELECT COUNT(*) FROM entity_annotation WHERE source_id=?",(args.source_id,)).fetchone()[0]
    missing=db.execute("""SELECT COUNT(*) FROM entity_annotation a LEFT JOIN gene_pair g ON g.gene_pair_id=a.entity_id
      WHERE a.source_id=? AND a.entity_type='gene_pair' AND g.gene_pair_id IS NULL""",(args.source_id,)).fetchone()[0]
    if source!=1: errors.append(f"expected one source row, found {source}")
    if annotations<1: errors.append("no annotations imported")
    if missing: errors.append(f"annotations with missing gene pair: {missing}")
    report={"status":"PASS" if not errors else "FAIL","errors":errors,"integrity":integrity,
            "foreign_key_violations":len(fk),"source_rows":source,"annotation_rows":annotations,"missing_gene_pairs":missing}
    args.output.write_text(json.dumps(report,indent=2),encoding="utf-8"); print(json.dumps(report,indent=2)); db.close()
    return 1 if errors else 0
if __name__=="__main__": raise SystemExit(main())
