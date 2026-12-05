#!/usr/bin/env python3
"""Backfill auditable context Claims for one existing literature fusion in Neo4j.

Default mode is dry-run: it reads only the cited Claim sentences, writes a
JSONL audit/report and makes no graph changes.  ``--apply`` is deliberately
required before it creates CONTEXT_EVIDENCE Claims.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

BIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BIN))
from common import stable_id, utc_now, write_jsonl
from context_admission import admit, find_candidates, load_terms, ontology_namespace


SOURCE_CLAIMS_QUERY = """
    MATCH (a:Article)-[:ASSERTS]->(c:Claim)-[:ABOUT]->(e:Entity)
    WHERE toUpper(replace(replace(coalesce(e.normalized_id,e.label), '--', '|'), '::', '|')) = $fusion
      AND c.evidence_sentence IS NOT NULL
    RETURN DISTINCT c.claim_id AS claim_id, c.article_id AS article_id, a.canonical_id AS article_canonical_id,
      e.entity_id AS subject_entity_id, c.subject_type AS subject_type, c.discourse_role AS discourse_role,
      c.evidence_type AS evidence_type, c.evidence_sentence AS evidence_sentence,
      c.evidence_paragraph AS evidence_paragraph, c.source_scope AS source_scope, c.context_quality AS context_quality
"""


def fusion_match(sentence: str, fusion_id: str) -> re.Match[str] | None:
    parts = [part.strip() for part in fusion_id.replace("--", "|").replace("::", "|").split("|") if part.strip()]
    if len(parts) != 2:
        raise ValueError("--fusion must be a direction-preserving pair such as EWSR1|FLI1")
    pattern = re.compile(
        rf"(?<![A-Za-z0-9]){re.escape(parts[0])}\s*(?:--|::|:|[-/])\s*{re.escape(parts[1])}(?![A-Za-z0-9])",
        re.I,
    )
    return pattern.search(sentence)


def context_rows(records: list[dict], fusion_id: str, terms: list) -> tuple[list[dict], list[dict]]:
    claims: list[dict] = []
    audit: list[dict] = []
    for record in records:
        sentence = str(record.get("evidence_sentence") or "").strip()
        match = fusion_match(sentence, fusion_id)
        accepted, decisions = admit(sentence, match.start() if match else None, match.end() if match else None,
                                    find_candidates(sentence, terms))
        for decision in decisions:
            audit.append({"source_claim_id": record["claim_id"], "article_id": record.get("article_id"),
                          "fusion_id": fusion_id, **decision})
        for candidate in accepted:
            kind = candidate.term.entity_type
            predicate = ("DETECTED_IN" if record.get("evidence_type") == "SAMPLE_DETECTION"
                         else "ASSOCIATED_WITH_CLINICAL_CONTEXT") if kind == "disease" else (
                         "ASSOCIATED_WITH_PATHWAY" if kind == "pathway" else "ASSOCIATED_WITH_DRUG_RESPONSE")
            claims.append({
                "claim_id": stable_id("context-backfill", record["claim_id"], predicate, candidate.term.ontology_id,
                                      candidate.start, candidate.end),
                "article_canonical_id": record["article_canonical_id"],
                "subject_entity_id": record["subject_entity_id"], "article_id": record.get("article_id"),
                "subject_type": record.get("subject_type") or "fusion", "subject_id": fusion_id,
                "predicate": predicate, "object_type": kind, "object_id": candidate.term.ontology_id,
                "object_text": candidate.term.label, "cancer_type": candidate.term.label if kind == "disease" else None,
                "polarity": "AFFIRMED", "certainty": "HIGH", "discourse_role": record.get("discourse_role") or "AUTHOR_RESULT",
                "evidence_type": record.get("evidence_type") or "LITERATURE_MENTION", "assertion_status": "OBSERVED",
                "evidence_sentence": sentence, "evidence_paragraph": record.get("evidence_paragraph"),
                "evidence_start": candidate.start, "evidence_end": candidate.end,
                "normalization_json": json.dumps({"namespace": ontology_namespace(candidate.term.ontology_id),
                                                   "id": candidate.term.ontology_id, "label": candidate.term.label}, sort_keys=True),
                "gating_codes": "SAME_SENTENCE_FUSION_GROUNDED", "evidence_strength": "ASSOCIATION_CANDIDATE",
                "source_scope": record.get("source_scope") or "SENTENCE_ONLY",
                "context_quality": record.get("context_quality") or "SENTENCE_ONLY",
                "extractor_name": "context-admission-neo4j-backfill", "extractor_version": "1.0.0",
                "extractor_confidence": 1.0, "review_status": "CANDIDATE", "graph_layer": "CONTEXT_EVIDENCE",
                "reviewer_comment": f"Backfilled from source Claim {record['claim_id']}; inspect audit before clinical reuse.",
            })
    return claims, audit


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fusion", required=True, help="e.g. EWSR1|FLI1")
    ap.add_argument("--audit-output", type=Path, required=True)
    ap.add_argument("--report", type=Path, required=True)
    ap.add_argument("--context-ontology", type=Path, default=BIN.parent / "resources" / "context_ontology.tsv")
    ap.add_argument(
        "--entity-types", default="disease,pathway,drug",
        help="Comma-separated context entity types to backfill (default: disease,pathway,drug).",
    )
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--neo4j-uri", default=os.getenv("NEO4J_URI", "bolt://127.0.0.1:7687"))
    ap.add_argument("--neo4j-username", default=os.getenv("NEO4J_USERNAME", "neo4j"))
    ap.add_argument("--neo4j-password", default=os.getenv("NEO4J_PASSWORD", ""))
    ap.add_argument("--neo4j-database", default=os.getenv("NEO4J_DATABASE", "neo4j"))
    args = ap.parse_args()
    if not args.neo4j_password:
        raise SystemExit("NEO4J_PASSWORD is required (use the data API service environment; do not put it in shell history).")
    from neo4j import GraphDatabase
    fusion = args.fusion.replace("--", "|").replace("::", "|").upper()
    allowed_entity_types = {value.strip().casefold() for value in args.entity_types.split(",") if value.strip()}
    valid_entity_types = {"disease", "pathway", "drug"}
    unknown_entity_types = allowed_entity_types.difference(valid_entity_types)
    if not allowed_entity_types or unknown_entity_types:
        raise SystemExit(
            "--entity-types must contain one or more of: disease,pathway,drug"
        )
    terms = [term for term in load_terms(args.context_ontology) if term.entity_type in allowed_entity_types]
    driver = GraphDatabase.driver(args.neo4j_uri, auth=(args.neo4j_username, args.neo4j_password))
    with driver.session(database=args.neo4j_database) as session:
        records = [item.data() for item in session.run(SOURCE_CLAIMS_QUERY, fusion=fusion)]
        claims, audit = context_rows(records, fusion, terms)
        if args.apply:
            # Replace only claims created by this tool for this exact fusion.
            # This makes a corrected re-run recover safely from an interrupted
            # or earlier faulty backfill without touching primary evidence.
            session.run("""
                MATCH (c:Claim)
                WHERE c.extractor_name='context-admission-neo4j-backfill' AND c.subject_id=$fusion
                DETACH DELETE c
            """, fusion=fusion).consume()
        if args.apply and claims:
            session.run("""
                UNWIND $rows AS row
                MATCH (a:Article {canonical_id:row.article_canonical_id})
                MATCH (e:Entity {entity_id:row.subject_entity_id})
                MERGE (c:Claim {claim_id:row.claim_id}) SET c += row
                MERGE (a)-[:ASSERTS]->(c)
                MERGE (c)-[:ABOUT]->(e)
            """, rows=claims).consume()
    driver.close()
    write_jsonl(args.audit_output, audit)
    report = {"generated_at": utc_now(), "fusion": fusion, "mode": "apply" if args.apply else "dry_run",
              "entity_types": sorted(allowed_entity_types), "source_claims": len(records), "context_claims": len(claims),
              "accepted": sum(row["decision"] == "ACCEPT" for row in audit),
              "rejected": sum(row["decision"] == "REJECT" for row in audit), "audit": str(args.audit_output)}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
