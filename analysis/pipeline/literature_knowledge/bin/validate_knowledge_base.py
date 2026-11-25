#!/usr/bin/env python3
from __future__ import annotations

import argparse, json, sqlite3
from pathlib import Path

REQUIRED = {"article","acquisition","parsed_document","passage","entity","mention","relation","literature_claim","case_image_evidence","case_image_fusion","provenance_activity","knowledge_release"}


def main() -> int:
    ap=argparse.ArgumentParser(); ap.add_argument("--database",type=Path,required=True); ap.add_argument("--output",type=Path,required=True); ap.add_argument("--fail-on-error",action="store_true"); ap.add_argument("--allow-empty",action="store_true",help="Allow a valid incremental window with no retained articles"); args=ap.parse_args()
    db=sqlite3.connect(args.database); errors=[]; warnings=[]
    try:
        integrity=db.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity!="ok": errors.append(f"integrity_check: {integrity}")
        fk=db.execute("PRAGMA foreign_key_check").fetchall()
        if fk: errors.append(f"foreign_key_check: {len(fk)} violations")
        tables={x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if REQUIRED-tables: errors.append("missing tables: "+", ".join(sorted(REQUIRED-tables)))
        counts={t:db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in REQUIRED if t in tables}
        if counts.get("article", 0) == 0:
            if args.allow_empty: warnings.append("incremental window contains no retained articles")
            else: errors.append("knowledge base contains no articles")
        if counts.get("knowledge_release", 0) != 1: errors.append("expected exactly one knowledge release")
        no_source=db.execute("SELECT COUNT(*) FROM relation r LEFT JOIN article a USING(article_id) WHERE a.article_id IS NULL").fetchone()[0]
        if no_source: errors.append(f"relations without article source: {no_source}")
        claims_without_source=db.execute("SELECT COUNT(*) FROM literature_claim c LEFT JOIN article a USING(article_id) WHERE a.article_id IS NULL").fetchone()[0]
        if claims_without_source: errors.append(f"claims without article source: {claims_without_source}")
        claims_without_context=db.execute("SELECT COUNT(*) FROM literature_claim WHERE context_quality='SENTENCE_ONLY'").fetchone()[0]
        paragraph_claims=db.execute("SELECT COUNT(*) FROM literature_claim WHERE passage_id IS NOT NULL AND context_quality='PARAGRAPH_LINKED'").fetchone()[0]
        weak_functional=db.execute("SELECT COUNT(*) FROM literature_claim WHERE evidence_type='FUNCTIONAL_ASSAY' AND (passage_id IS NULL OR outcome IS NULL OR study_design IS NULL)").fetchone()[0]
        if claims_without_context: warnings.append(f"claims limited to sentence context: {claims_without_context}")
        if weak_functional: warnings.append(f"functional candidates missing paragraph/design/outcome context: {weak_functional}")
        duplicate_claims=db.execute("""
            SELECT COUNT(*) FROM (
              SELECT article_id,upper(replace(subject_id,'--','|')),predicate,polarity,certainty,
                     discourse_role,lower(trim(evidence_sentence)),COUNT(*) n
              FROM literature_claim
              GROUP BY 1,2,3,4,5,6,7 HAVING n>1
            )
        """).fetchone()[0]
        if duplicate_claims: errors.append(f"duplicate claim groups: {duplicate_claims}")
        unknown_license=db.execute("SELECT COUNT(*) FROM acquisition WHERE status LIKE 'retrieved_open%' AND COALESCE(license,'')='' ").fetchone()[0]
        if unknown_license: warnings.append(f"retrieved full text with unspecified license: {unknown_license}")
        unlicensed_images=db.execute("SELECT COUNT(*) FROM case_image_evidence WHERE COALESCE(license,'')='' ").fetchone()[0]
        if unlicensed_images: errors.append(f"case images without license: {unlicensed_images}")
        orphan_images=db.execute("SELECT COUNT(*) FROM case_image_evidence i LEFT JOIN case_image_fusion f USING(image_id) WHERE f.image_id IS NULL").fetchone()[0]
        if orphan_images: errors.append(f"case images without fusion link: {orphan_images}")
    finally: db.close()
    report={"status":"PASS" if not errors else "FAIL","errors":errors,"warnings":warnings,"counts":counts,
            "claim_context":{"paragraph_linked":paragraph_claims,"sentence_only":claims_without_context}}
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8"); print(json.dumps(report))
    return 1 if errors and args.fail_on_error else 0
if __name__=="__main__": raise SystemExit(main())
