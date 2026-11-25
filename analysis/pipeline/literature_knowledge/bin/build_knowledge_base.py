#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import deduplicate_claims, read_jsonl, sha256_file, stable_id, utc_now

SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE article(article_id TEXT PRIMARY KEY, source_id TEXT NOT NULL, doi TEXT, pmid TEXT, pmcid TEXT,
 title TEXT NOT NULL, abstract TEXT, authors TEXT, journal TEXT, publication_date TEXT, is_open_access INTEGER NOT NULL,
 license TEXT, record_url TEXT, discovery_source TEXT NOT NULL, metadata_json TEXT NOT NULL);
CREATE TABLE acquisition(article_id TEXT PRIMARY KEY REFERENCES article(article_id), status TEXT NOT NULL,
 source_url TEXT, local_path TEXT, media_type TEXT, sha256 TEXT, retrieved_at TEXT NOT NULL, license TEXT, error TEXT);
CREATE TABLE parsed_document(article_id TEXT PRIMARY KEY REFERENCES article(article_id), parser TEXT NOT NULL,
 parser_version TEXT NOT NULL, parsed_at TEXT NOT NULL, text TEXT, sections_json TEXT NOT NULL, error TEXT);
CREATE TABLE passage(passage_id TEXT PRIMARY KEY, article_id TEXT NOT NULL REFERENCES article(article_id),
 ordinal INTEGER NOT NULL, section_name TEXT NOT NULL, section_type TEXT NOT NULL, paragraph_index INTEGER NOT NULL,
 text TEXT NOT NULL, source_scope TEXT NOT NULL, parser TEXT, parser_version TEXT, UNIQUE(article_id,ordinal));
CREATE TABLE entity(entity_id TEXT PRIMARY KEY, entity_type TEXT NOT NULL CHECK(entity_type IN ('gene','fusion','pathway','fusion_rna')),
 label TEXT NOT NULL, normalized_id TEXT, attributes_json TEXT NOT NULL);
CREATE TABLE mention(mention_id TEXT PRIMARY KEY, article_id TEXT NOT NULL REFERENCES article(article_id),
 entity_id TEXT NOT NULL REFERENCES entity(entity_id), surface_text TEXT NOT NULL, start_offset INTEGER, end_offset INTEGER,
 sentence TEXT NOT NULL, extractor TEXT NOT NULL, confidence REAL NOT NULL CHECK(confidence BETWEEN 0 AND 1));
CREATE TABLE relation(relation_id TEXT PRIMARY KEY, article_id TEXT NOT NULL REFERENCES article(article_id),
 subject_id TEXT NOT NULL REFERENCES entity(entity_id), predicate TEXT NOT NULL, object_id TEXT NOT NULL REFERENCES entity(entity_id),
 sentence TEXT NOT NULL, extractor TEXT NOT NULL, confidence REAL NOT NULL CHECK(confidence BETWEEN 0 AND 1));
CREATE TABLE literature_claim(claim_id TEXT PRIMARY KEY, article_id TEXT NOT NULL REFERENCES article(article_id),
 subject_type TEXT NOT NULL,subject_id TEXT NOT NULL,predicate TEXT NOT NULL,object_type TEXT,object_id TEXT,object_text TEXT,
 polarity TEXT NOT NULL,certainty TEXT NOT NULL,discourse_role TEXT NOT NULL,evidence_type TEXT NOT NULL,assertion_status TEXT,
 cancer_type TEXT,cell_line TEXT,sample_context TEXT,assay_method TEXT,validation_method TEXT,section_name TEXT,
 passage_id TEXT REFERENCES passage(passage_id),evidence_sentence TEXT NOT NULL,evidence_paragraph TEXT,
 study_design TEXT,model_system TEXT,comparator TEXT,outcome TEXT,evidence_strength TEXT NOT NULL,
 source_scope TEXT NOT NULL,context_quality TEXT NOT NULL,extractor_name TEXT NOT NULL,extractor_version TEXT NOT NULL,
 extractor_confidence REAL,review_status TEXT NOT NULL,reviewer_comment TEXT,
 neural_confidence REAL,evidence_state TEXT,model_name TEXT,graph_layer TEXT,validation_codes TEXT);
CREATE TABLE case_image_evidence(image_id TEXT PRIMARY KEY, article_id TEXT NOT NULL REFERENCES article(article_id),
 figure_id TEXT NOT NULL, figure_label TEXT NOT NULL, caption TEXT NOT NULL, image_modality TEXT NOT NULL,
 case_context TEXT NOT NULL, same_sample_fusion_status TEXT NOT NULL, source_url TEXT, media_locator TEXT,
 license TEXT, source_scope TEXT NOT NULL, review_status TEXT NOT NULL,
 UNIQUE(article_id,figure_id));
CREATE TABLE case_image_fusion(image_id TEXT NOT NULL REFERENCES case_image_evidence(image_id),
 fusion_entity_id TEXT NOT NULL REFERENCES entity(entity_id), PRIMARY KEY(image_id,fusion_entity_id));
CREATE TABLE provenance_activity(activity_id TEXT PRIMARY KEY, activity_type TEXT NOT NULL, started_at TEXT,
 ended_at TEXT, agent TEXT NOT NULL, parameters_json TEXT NOT NULL, source_url TEXT, record_count INTEGER);
CREATE TABLE knowledge_release(release_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, query TEXT NOT NULL,
 schema_version TEXT NOT NULL, input_fingerprints_json TEXT NOT NULL);
CREATE INDEX idx_article_doi ON article(doi); CREATE INDEX idx_mention_article ON mention(article_id);
CREATE INDEX idx_mention_entity ON mention(entity_id); CREATE INDEX idx_relation_article ON relation(article_id);
CREATE INDEX idx_relation_subject ON relation(subject_id, predicate); CREATE INDEX idx_relation_object ON relation(object_id, predicate);
CREATE INDEX idx_claim_subject ON literature_claim(subject_id,evidence_type,polarity);
CREATE INDEX idx_claim_article ON literature_claim(article_id);
CREATE INDEX idx_passage_article_section ON passage(article_id,section_type,ordinal);
CREATE VIEW v_evidence_edge AS SELECT r.relation_id,r.subject_id,r.predicate,r.object_id,r.confidence,
 r.article_id,a.doi,a.pmid,a.pmcid,a.title,a.license,r.sentence,r.extractor FROM relation r JOIN article a USING(article_id);
CREATE VIEW v_claim_context AS SELECT c.*,a.doi,a.pmid,a.title,p.text AS source_paragraph,p.section_type
 FROM literature_claim c JOIN article a USING(article_id) LEFT JOIN passage p USING(passage_id);
"""


def unique_by(rows: list[dict], key: str) -> list[dict]:
    """Return one deterministic row per primary key, preserving first-seen order."""
    unique: dict[str, dict] = {}
    for row in rows:
        value = row.get(key)
        if value is None:
            raise ValueError(f"Missing required identifier {key!r} in row: {row!r}")
        # Later copies may contain more complete acquisition/parser metadata.
        unique[value] = row
    return list(unique.values())


def normalize_passages(rows: list[dict]) -> tuple[list[dict], dict[str, str]]:
    """Deduplicate passages by the schema key and return old-to-canonical IDs."""
    canonical_by_location: dict[tuple[str, int], dict] = {}
    aliases: dict[str, str] = {}
    for row in unique_by(rows, "passage_id"):
        location = (row["article_id"], int(row["ordinal"]))
        canonical = canonical_by_location.get(location)
        if canonical is None:
            canonical_by_location[location] = row
            aliases[row["passage_id"]] = row["passage_id"]
        else:
            aliases[row["passage_id"]] = canonical["passage_id"]
    return list(canonical_by_location.values()), aliases


def main() -> int:
    ap = argparse.ArgumentParser()
    for name in ("articles","events","manifest","parsed","passages","entities","mentions","relations","claims","case-images"):
        ap.add_argument(f"--{name}", type=Path, required=True)
    ap.add_argument("--query", required=True); ap.add_argument("--database", type=Path, required=True)
    ap.add_argument("--annotations", type=Path, required=True); ap.add_argument("--provenance", type=Path, required=True); args = ap.parse_args()
    if args.database.exists(): args.database.unlink()
    articles = unique_by(read_jsonl(args.articles), "article_id")
    manifests = unique_by(read_jsonl(args.manifest), "article_id")
    parsed = unique_by(read_jsonl(args.parsed), "article_id")
    passages, passage_aliases = normalize_passages(read_jsonl(args.passages))
    entities = unique_by(read_jsonl(args.entities), "entity_id")
    mentions = unique_by(read_jsonl(args.mentions), "mention_id")
    relations = unique_by(read_jsonl(args.relations), "relation_id")
    claims = unique_by(read_jsonl(args.claims), "claim_id")
    case_images = unique_by(read_jsonl(args.case_images), "image_id")
    for claim in claims:
        passage_id = claim.get("passage_id")
        if passage_id in passage_aliases:
            claim["passage_id"] = passage_aliases[passage_id]
    # Defence in depth: every claim extractor must satisfy the same semantic
    # uniqueness contract before records are written to the knowledge base.
    claims = deduplicate_claims(claims)
    db = sqlite3.connect(args.database)
    try:
        db.executescript(SCHEMA)
        with db:
            for a in articles:
                db.execute("INSERT INTO article VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (a["article_id"],a["source_id"],a.get("doi"),a.get("pmid"),a.get("pmcid"),a.get("title", ""),a.get("abstract"),a.get("authors"),a.get("journal"),a.get("publication_date"),int(bool(a.get("is_open_access"))),a.get("license"),a.get("record_url"),a.get("discovery_source", "unknown"),json.dumps(a,ensure_ascii=False)))
            for x in manifests:
                db.execute("INSERT INTO acquisition VALUES (?,?,?,?,?,?,?,?,?)", (x["article_id"],x["status"],x.get("source_url"),x.get("local_path"),x.get("media_type"),x.get("sha256"),x["retrieved_at"],x.get("license"),x.get("error")))
            for x in parsed:
                db.execute("INSERT INTO parsed_document VALUES (?,?,?,?,?,?,?)", (x["article_id"],x["parser"],x["parser_version"],x["parsed_at"],x.get("text"),json.dumps(x.get("sections",[]),ensure_ascii=False),x.get("error")))
            for x in passages:
                db.execute("INSERT INTO passage VALUES (?,?,?,?,?,?,?,?,?,?)", (x["passage_id"],x["article_id"],x["ordinal"],x["section_name"],x["section_type"],x["paragraph_index"],x["text"],x["source_scope"],x.get("parser"),x.get("parser_version")))
            for x in entities:
                db.execute("INSERT INTO entity VALUES (?,?,?,?,?)", (x["entity_id"],x["entity_type"],x["label"],x.get("normalized_id"),json.dumps(x.get("attributes",{}),ensure_ascii=False)))
            for x in mentions:
                db.execute("INSERT INTO mention VALUES (?,?,?,?,?,?,?,?,?)", (x["mention_id"],x["article_id"],x["entity_id"],x["surface_text"],x.get("start"),x.get("end"),x["sentence"],x["extractor"],x["confidence"]))
            for x in relations:
                db.execute("INSERT INTO relation VALUES (?,?,?,?,?,?,?,?)", (x["relation_id"],x["article_id"],x["subject_id"],x["predicate"],x["object_id"],x["sentence"],x["extractor"],x["confidence"]))
            claim_columns = (
                "claim_id","article_id","subject_type","subject_id","predicate","object_type","object_id","object_text",
                "polarity","certainty","discourse_role","evidence_type","assertion_status","cancer_type","cell_line","sample_context",
                "assay_method","validation_method","section_name","passage_id","evidence_sentence","evidence_paragraph",
                "study_design","model_system","comparator","outcome","evidence_strength","source_scope","context_quality","extractor_name",
                "extractor_version","extractor_confidence","review_status","reviewer_comment",
                "neural_confidence","evidence_state","model_name","graph_layer","validation_codes",
            )
            for x in claims:
                sql = "INSERT INTO literature_claim (" + ",".join(claim_columns) + ") VALUES (" + ",".join("?" for _ in claim_columns) + ")"
                db.execute(sql, tuple(x.get(c) for c in claim_columns))
            for x in case_images:
                db.execute(
                    "INSERT INTO case_image_evidence VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (x["image_id"], x["article_id"], x["figure_id"], x["figure_label"], x["caption"],
                     x["image_modality"], x["case_context"], x["same_sample_fusion_status"], x.get("source_url"),
                     x.get("media_locator"), x.get("license"), x["source_scope"], x["review_status"]),
                )
                for fusion_entity_id in x.get("fusion_entity_ids", []):
                    db.execute("INSERT OR IGNORE INTO case_image_fusion VALUES (?,?)", (x["image_id"], fusion_entity_id))
            for x in unique_by(read_jsonl(args.events), "activity_id"):
                db.execute("INSERT INTO provenance_activity VALUES (?,?,?,?,?,?,?,?)", (x["activity_id"],x["activity_type"],x.get("started_at"),x.get("ended_at"),x.get("agent","unknown"),json.dumps({"query":x.get("query")},ensure_ascii=False),x.get("source_url"),x.get("record_count")))
            fingerprints = {p.name: sha256_file(p) for p in (args.articles,args.manifest,args.parsed,args.passages,args.entities,args.mentions,args.relations,args.claims,args.case_images)}
            db.execute("INSERT INTO knowledge_release VALUES (?,?,?,?,?)", (stable_id("release",args.query,*fingerprints.values()),utc_now(),args.query,"0.6.0",json.dumps(fingerprints,sort_keys=True)))
    finally: db.close()
    entity_map = {x["entity_id"]: x for x in entities}; article_map = {x["article_id"]: x for x in articles}
    with args.annotations.open("w",encoding="utf-8",newline="") as handle:
        fields = ["entity_type","entity_id","annotation_type","annotation_value","evidence_level","source_record_id"]
        out = csv.DictWriter(handle,fieldnames=fields,delimiter="\t",lineterminator="\n"); out.writeheader()
        exported = set()
        for r in relations:
            subject, obj = entity_map[r["subject_id"]], entity_map[r["object_id"]]; article = article_map[r["article_id"]]
            if subject["entity_type"] == "fusion":
                record = ("gene_pair",subject["label"],r["predicate"],obj["label"],"REPORTED",article.get("doi") or article.get("pmid") or article["article_id"])
                if record not in exported:
                    out.writerow(dict(zip(fields, record))); exported.add(record)
    neural_claims = [row for row in claims if row.get("extractor_name") == "neural-symbolic-literature"]
    prov = {"generated_at":utc_now(),"query":args.query,"schema_version":"0.6.0","inputs":fingerprints,
            "counts":{"articles":len(articles),"passages":len(passages),"entities":len(entities),"mentions":len(mentions),"relations":len(relations),"claims":len(claims),"case_images":len(case_images)},
            "claim_extraction": {
                "extractors": sorted({str(row.get("extractor_name") or "unknown") for row in claims}),
                "neural_claim_count": len(neural_claims),
                "neural_models": sorted({str(row.get("model_name")) for row in neural_claims if row.get("model_name")}),
            },
            "policy":"Full text is acquired only from declared open-access endpoints; metadata/abstract records remain traceable when full text is unavailable."}
    args.provenance.write_text(json.dumps(prov,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(prov["counts"])); return 0


if __name__ == "__main__": raise SystemExit(main())
