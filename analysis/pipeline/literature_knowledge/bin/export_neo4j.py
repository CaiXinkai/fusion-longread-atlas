#!/usr/bin/env python3
"""Idempotently project the versioned literature SQLite database into Neo4j."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "agent_backend"))
from common import sha256_file
from rag.neo4j_retriever import OllamaEmbedder


def chunks(rows: list[dict[str, Any]], size: int) -> Iterable[list[dict[str, Any]]]:
    for offset in range(0, len(rows), size):
        yield rows[offset:offset + size]


def rows(db: sqlite3.Connection, sql: str) -> list[dict[str, Any]]:
    return [dict(row) for row in db.execute(sql).fetchall()]


def execute_batches(session: Any, cypher: str, values: list[dict[str, Any]], size: int = 250) -> None:
    for batch in chunks(values, size):
        session.run(cypher, rows=batch).consume()


def article_key(article: dict[str, Any]) -> str:
    if article.get("pmid"):
        return "pmid:" + str(article["pmid"]).strip()
    if article.get("doi"):
        return "doi:" + str(article["doi"]).strip().lower()
    if article.get("pmcid"):
        return "pmcid:" + str(article["pmcid"]).strip().upper()
    return "article:" + str(article["article_id"])


def entity_lookup_key(value: Any) -> str:
    """Normalize the public identifiers used by claims and extracted entities."""
    return str(value or "").strip().upper().replace("--", "|").replace("::", "|")


def attach_claim_entity_ids(claims: list[dict[str, Any]], entities: list[dict[str, Any]]) -> int:
    """Resolve claim subject identifiers to internal Entity primary keys."""
    lookup: dict[str, str] = {}
    for entity in entities:
        for value in (entity.get("entity_id"), entity.get("normalized_id"), entity.get("label")):
            key = entity_lookup_key(value)
            if key:
                lookup.setdefault(key, entity["entity_id"])
    unresolved = 0
    for claim in claims:
        claim["subject_entity_id"] = lookup.get(entity_lookup_key(claim.get("subject_id")))
        unresolved += int(claim["subject_entity_id"] is None)
    return unresolved


def merge_article_nodes(session: Any, keeper: str, duplicate: str) -> None:
    """Move supported relationships to one Article node before deleting its duplicate."""
    session.run("""
      MATCH (keep:Article),(dup:Article)
      WHERE elementId(keep)=$keeper AND elementId(dup)=$duplicate
      SET keep.doi=coalesce(keep.doi,dup.doi),keep.pmid=coalesce(keep.pmid,dup.pmid),
          keep.pmcid=coalesce(keep.pmcid,dup.pmcid),keep.title=coalesce(keep.title,dup.title),
          keep.journal=coalesce(keep.journal,dup.journal),
          keep.publication_date=coalesce(keep.publication_date,dup.publication_date),
          keep.license=coalesce(keep.license,dup.license),keep.record_url=coalesce(keep.record_url,dup.record_url)
    """, keeper=keeper, duplicate=duplicate).consume()
    for relationship in ("HAS_PASSAGE", "MENTIONS", "REPORTS_RELATION", "ASSERTS", "HAS_CASE_IMAGE"):
        session.run(f"""
          MATCH (keep:Article),(dup:Article)-[:{relationship}]->(target)
          WHERE elementId(keep)=$keeper AND elementId(dup)=$duplicate
          MERGE (keep)-[:{relationship}]->(target)
        """, keeper=keeper, duplicate=duplicate).consume()
    session.run("""
      MATCH (release:KnowledgeRelease)-[:CONTAINS]->(dup:Article),(keep:Article)
      WHERE elementId(keep)=$keeper AND elementId(dup)=$duplicate
      MERGE (release)-[:CONTAINS]->(keep)
    """, keeper=keeper, duplicate=duplicate).consume()
    session.run("""
      MATCH (dup:Article) WHERE elementId(dup)=$duplicate DETACH DELETE dup
    """, duplicate=duplicate).consume()


def upsert_articles(session: Any, articles: list[dict[str, Any]]) -> None:
    """Upsert articles across releases even when DOI/PMID availability changes identity priority."""
    for row in articles:
        matches = session.run("""
          MATCH (a:Article)
          WHERE a.canonical_id=$canonical_id OR a.article_id=$article_id
          RETURN elementId(a) AS id
          ORDER BY CASE WHEN a.canonical_id=$canonical_id THEN 0 ELSE 1 END, id
        """, canonical_id=row["canonical_id"], article_id=row["article_id"]).data()
        if matches:
            keeper = matches[0]["id"]
            for duplicate in (item["id"] for item in matches[1:]):
                merge_article_nodes(session, keeper, duplicate)
            session.run("""
              MATCH (a:Article) WHERE elementId(a)=$keeper SET a += $properties
            """, keeper=keeper, properties=row).consume()
        else:
            session.run("CREATE (a:Article) SET a = $properties", properties=row).consume()


def migrate_article_identity(session: Any) -> None:
    """Collapse legacy Article duplicates before enforcing canonical identifiers."""
    session.run("""
      MATCH (a:Article)
      SET a.canonical_id = CASE
        WHEN a.pmid IS NOT NULL AND trim(toString(a.pmid)) <> '' THEN 'pmid:' + trim(toString(a.pmid))
        WHEN a.doi IS NOT NULL AND trim(a.doi) <> '' THEN 'doi:' + toLower(trim(a.doi))
        WHEN a.pmcid IS NOT NULL AND trim(a.pmcid) <> '' THEN 'pmcid:' + toUpper(trim(a.pmcid))
        ELSE 'article:' + a.article_id END
    """).consume()
    duplicate_groups = session.run("""
      MATCH (a:Article)
      WITH a.canonical_id AS key, collect(elementId(a)) AS ids
      WHERE key IS NOT NULL AND size(ids) > 1
      RETURN key, ids
    """).data()
    for group in duplicate_groups:
        keeper, *duplicates = group["ids"]
        for duplicate in duplicates:
            merge_article_nodes(session, keeper, duplicate)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--database", type=Path, required=True)
    ap.add_argument("--core-database", type=Path)
    ap.add_argument("--neo4j-uri", default=os.getenv("NEO4J_URI", "bolt://127.0.0.1:7687"))
    ap.add_argument("--neo4j-username", default=os.getenv("NEO4J_USERNAME", "neo4j"))
    ap.add_argument("--neo4j-password", default=os.getenv("NEO4J_PASSWORD", ""))
    ap.add_argument("--neo4j-database", default=os.getenv("NEO4J_DATABASE", "neo4j"))
    ap.add_argument("--embedding-model", default=os.getenv("RAG_EMBEDDING_MODEL", "bge-m3"))
    ap.add_argument("--embedding-batch-size", type=int,
                    default=int(os.getenv("RAG_EMBEDDING_BATCH_SIZE", "8")))
    ap.add_argument("--skip-embeddings", action="store_true")
    ap.add_argument("--report", type=Path, required=True)
    args = ap.parse_args()
    if not args.neo4j_password:
        raise SystemExit("--neo4j-password or NEO4J_PASSWORD is required")
    try:
        from neo4j import GraphDatabase
    except ImportError as exc:
        raise SystemExit("Install requirements-rag.txt before exporting") from exc

    db = sqlite3.connect(f"file:{args.database.resolve().as_posix()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    articles = rows(db, "SELECT article_id,doi,pmid,pmcid,title,journal,publication_date,license,record_url FROM article")
    passages = rows(db, "SELECT passage_id,article_id,ordinal,section_name,section_type,text,source_scope,parser,parser_version FROM passage")
    entities = rows(db, "SELECT entity_id,entity_type,label,normalized_id,attributes_json FROM entity")
    mentions = rows(db, "SELECT DISTINCT article_id,entity_id FROM mention")
    relations = rows(db, "SELECT relation_id,article_id,subject_id,predicate,object_id,sentence,extractor,confidence FROM relation")
    claims = rows(db, "SELECT * FROM literature_claim")
    case_images = rows(db, "SELECT * FROM case_image_evidence")
    case_image_fusions = rows(db, "SELECT * FROM case_image_fusion")
    release = dict(db.execute("SELECT * FROM knowledge_release ORDER BY created_at DESC LIMIT 1").fetchone())
    db.close()
    article_keys = {row["article_id"]: article_key(row) for row in articles}
    for row in articles:
        row["canonical_id"] = article_keys[row["article_id"]]
    for collection in (passages, mentions, relations, claims, case_images):
        for row in collection:
            row["article_canonical_id"] = article_keys[row["article_id"]]
    unresolved_claim_entities = attach_claim_entity_ids(claims, entities)
    core: dict[str, list[dict[str, Any]]] = {}
    if args.core_database:
        core_db = sqlite3.connect(f"file:{args.core_database.resolve().as_posix()}?mode=ro", uri=True)
        core_db.row_factory = sqlite3.Row
        core = {
            "gene_pairs": rows(core_db, "SELECT * FROM gene_pair"),
            "breakpoints": rows(core_db, "SELECT * FROM breakpoint"),
            "isoforms": rows(core_db, "SELECT * FROM isoform"),
            "samples": rows(core_db, "SELECT sample_id,cohort,cell_line,cancer,project,platform,source_database,sex,total_reads,mapped_reads,mapping_rate FROM sample"),
            "gene_pair_calls": rows(core_db, "SELECT sample_id,gene_pair_id,sample_support_reads,high_confidence_reason,main_analysis_eligible FROM gene_pair_sample_call"),
            "breakpoint_calls": rows(core_db, "SELECT sample_id,breakpoint_id,sample_support_reads,high_confidence_reason,resolution_status,main_analysis_eligible FROM breakpoint_sample_call"),
            "isoform_calls": rows(core_db, "SELECT sample_id,isoform_id,sample_support_reads,high_confidence_reason,parent_breakpoint_resolution_status,main_analysis_eligible FROM isoform_sample_call"),
        }
        core_db.close()

    embeddings: list[list[float]] = []
    if not args.skip_embeddings and passages:
        embedder = OllamaEmbedder(model=args.embedding_model)
        for batch in chunks(passages, max(1, args.embedding_batch_size)):
            embeddings.extend(embedder.embed([item["text"] for item in batch]))
        for passage, embedding in zip(passages, embeddings, strict=True):
            passage["embedding"] = embedding
    dimensions = len(embeddings[0]) if embeddings else 0

    driver = GraphDatabase.driver(args.neo4j_uri, auth=(args.neo4j_username, args.neo4j_password))
    with driver.session(database=args.neo4j_database) as session:
        migrate_article_identity(session)
        for statement in (
            "CREATE CONSTRAINT article_id IF NOT EXISTS FOR (n:Article) REQUIRE n.article_id IS UNIQUE",
            "CREATE CONSTRAINT article_canonical_id IF NOT EXISTS FOR (n:Article) REQUIRE n.canonical_id IS UNIQUE",
            "CREATE CONSTRAINT passage_id IF NOT EXISTS FOR (n:Passage) REQUIRE n.passage_id IS UNIQUE",
            "CREATE CONSTRAINT entity_id IF NOT EXISTS FOR (n:Entity) REQUIRE n.entity_id IS UNIQUE",
            "CREATE CONSTRAINT claim_id IF NOT EXISTS FOR (n:Claim) REQUIRE n.claim_id IS UNIQUE",
            "CREATE CONSTRAINT case_image_id IF NOT EXISTS FOR (n:CaseImageEvidence) REQUIRE n.image_id IS UNIQUE",
            "CREATE CONSTRAINT relation_id IF NOT EXISTS FOR (n:ExtractedRelation) REQUIRE n.relation_id IS UNIQUE",
            "CREATE CONSTRAINT release_id IF NOT EXISTS FOR (n:KnowledgeRelease) REQUIRE n.release_id IS UNIQUE",
            "CREATE CONSTRAINT gene_pair_id IF NOT EXISTS FOR (n:GenePair) REQUIRE n.gene_pair_id IS UNIQUE",
            "CREATE CONSTRAINT gene_symbol IF NOT EXISTS FOR (n:Gene) REQUIRE n.symbol IS UNIQUE",
            "CREATE CONSTRAINT breakpoint_id IF NOT EXISTS FOR (n:Breakpoint) REQUIRE n.breakpoint_id IS UNIQUE",
            "CREATE CONSTRAINT isoform_id IF NOT EXISTS FOR (n:Isoform) REQUIRE n.isoform_id IS UNIQUE",
            "CREATE CONSTRAINT sample_id IF NOT EXISTS FOR (n:Sample) REQUIRE n.sample_id IS UNIQUE",
            "CREATE CONSTRAINT cell_line_name IF NOT EXISTS FOR (n:CellLine) REQUIRE n.name IS UNIQUE",
            "CREATE CONSTRAINT cancer_name IF NOT EXISTS FOR (n:Cancer) REQUIRE n.name IS UNIQUE",
            "CREATE FULLTEXT INDEX passage_fulltext IF NOT EXISTS FOR (n:Passage) ON EACH [n.text,n.section_name]",
        ):
            session.run(statement).consume()
        if dimensions:
            session.run(
                "CREATE VECTOR INDEX passage_embedding IF NOT EXISTS FOR (n:Passage) ON n.embedding "
                f"OPTIONS {{indexConfig: {{`vector.dimensions`: {int(dimensions)}, `vector.similarity_function`: 'cosine'}}}}"
            ).consume()
        upsert_articles(session, articles)
        execute_batches(session, """
          UNWIND $rows AS row MATCH (a:Article {canonical_id:row.article_canonical_id})
          MERGE (p:Passage {passage_id:row.passage_id}) SET p += row
          MERGE (a)-[:HAS_PASSAGE]->(p)
        """, passages)
        execute_batches(session, """
          UNWIND $rows AS row MERGE (e:Entity {entity_id:row.entity_id})
          SET e.entity_type=row.entity_type,e.label=row.label,e.normalized_id=row.normalized_id,e.attributes_json=row.attributes_json
        """, entities)
        execute_batches(session, """
          UNWIND $rows AS row MATCH (a:Article {canonical_id:row.article_canonical_id}),(e:Entity {entity_id:row.entity_id})
          MERGE (a)-[:MENTIONS]->(e)
        """, mentions)
        execute_batches(session, """
          UNWIND $rows AS row MATCH (a:Article {canonical_id:row.article_canonical_id}),
          (s:Entity {entity_id:row.subject_id}),(o:Entity {entity_id:row.object_id})
          MERGE (r:ExtractedRelation {relation_id:row.relation_id}) SET r += row
          MERGE (a)-[:REPORTS_RELATION]->(r)
          MERGE (r)-[:SUBJECT]->(s)
          MERGE (r)-[:OBJECT]->(o)
        """, relations)
        execute_batches(session, """
          UNWIND $rows AS row MATCH (a:Article {canonical_id:row.article_canonical_id})
          MERGE (c:Claim {claim_id:row.claim_id}) SET c += row
          MERGE (a)-[:ASSERTS]->(c)
          WITH row,c OPTIONAL MATCH (e:Entity {entity_id:row.subject_entity_id})
          FOREACH (_ IN CASE WHEN e IS NULL THEN [] ELSE [1] END | MERGE (c)-[:ABOUT]->(e))
          WITH row,c OPTIONAL MATCH (p:Passage {passage_id:row.passage_id})
          FOREACH (_ IN CASE WHEN p IS NULL THEN [] ELSE [1] END | MERGE (c)-[:SUPPORTED_BY]->(p))
        """, claims)
        execute_batches(session, """
          UNWIND $rows AS row MATCH (a:Article {canonical_id:row.article_canonical_id})
          MERGE (image:CaseImageEvidence {image_id:row.image_id}) SET image += row
          MERGE (a)-[:HAS_CASE_IMAGE]->(image)
        """, case_images)
        execute_batches(session, """
          UNWIND $rows AS row MATCH (image:CaseImageEvidence {image_id:row.image_id}),
          (fusion:Entity {entity_id:row.fusion_entity_id})
          MERGE (image)-[:ABOUT_FUSION]->(fusion)
        """, case_image_fusions)
        session.run("""
          MERGE (r:KnowledgeRelease {release_id:$release_id}) SET r += $properties
        """, release_id=release["release_id"], properties=release).consume()
        execute_batches(session, """
          UNWIND $rows AS row MATCH (r:KnowledgeRelease {release_id:row.release_id}),
          (a:Article {canonical_id:row.canonical_id}) MERGE (r)-[:CONTAINS]->(a)
        """, [{"release_id": release["release_id"], "canonical_id": row["canonical_id"]} for row in articles])
        if core:
            execute_batches(session, """
              UNWIND $rows AS row MERGE (n:GenePair {gene_pair_id:row.gene_pair_id}) SET n += row
              MERGE (left:Gene {symbol:row.left_gene}) MERGE (right:Gene {symbol:row.right_gene})
              MERGE (n)-[:LEFT_PARTNER]->(left) MERGE (n)-[:RIGHT_PARTNER]->(right)
            """, core["gene_pairs"])
            execute_batches(session, """
              UNWIND $rows AS row MATCH (g:GenePair {gene_pair_id:row.gene_pair_id})
              MERGE (n:Breakpoint {breakpoint_id:row.breakpoint_id}) SET n += row
              MERGE (g)-[:HAS_BREAKPOINT]->(n)
            """, core["breakpoints"])
            execute_batches(session, """
              UNWIND $rows AS row MATCH (b:Breakpoint {breakpoint_id:row.breakpoint_id})
              MERGE (n:Isoform {isoform_id:row.isoform_id}) SET n += row
              MERGE (b)-[:HAS_ISOFORM]->(n)
            """, core["isoforms"])
            execute_batches(session, """
              UNWIND $rows AS row MERGE (s:Sample {sample_id:row.sample_id}) SET s += row
              FOREACH (_ IN CASE WHEN row.cell_line IS NULL OR row.cell_line='' THEN [] ELSE [1] END |
                MERGE (c:CellLine {name:row.cell_line}) MERGE (s)-[:FROM_CELL_LINE]->(c))
              FOREACH (_ IN CASE WHEN row.cancer IS NULL OR row.cancer='' THEN [] ELSE [1] END |
                MERGE (c:Cancer {name:row.cancer}) MERGE (s)-[:HAS_CANCER_CONTEXT]->(c))
            """, core["samples"])
            execute_batches(session, """
              UNWIND $rows AS row MATCH (s:Sample {sample_id:row.sample_id}),(g:GenePair {gene_pair_id:row.gene_pair_id})
              MERGE (s)-[r:OBSERVED_GENE_PAIR]->(g) SET r += row
            """, core["gene_pair_calls"])
            execute_batches(session, """
              UNWIND $rows AS row MATCH (s:Sample {sample_id:row.sample_id}),(b:Breakpoint {breakpoint_id:row.breakpoint_id})
              MERGE (s)-[r:OBSERVED_BREAKPOINT]->(b) SET r += row
            """, core["breakpoint_calls"])
            execute_batches(session, """
              UNWIND $rows AS row MATCH (s:Sample {sample_id:row.sample_id}),(i:Isoform {isoform_id:row.isoform_id})
              MERGE (s)-[r:OBSERVED_ISOFORM]->(i) SET r += row
            """, core["isoform_calls"])
            session.run("""
              MATCH (e:Entity),(g:GenePair)
              WHERE e.entity_type='fusion' AND (e.normalized_id=g.gene_pair_id OR e.label=g.gene_pair_id OR e.label=g.fusion_name)
              MERGE (e)-[:MAPS_TO_ATLAS]->(g)
            """).consume()
    driver.close()
    report = {"release_id": release["release_id"], "embedding_model": None if args.skip_embeddings else args.embedding_model,
              "embedding_dimensions": dimensions, "counts": {"articles": len(articles), "passages": len(passages),
              "entities": len(entities), "mentions": len(mentions), "relations": len(relations), "claims": len(claims),
              "case_images": len(case_images),
              "claims_without_entity_match": unresolved_claim_entities,
              **{name: len(values) for name, values in core.items()}},
              "source_fingerprints": {"literature_database": sha256_file(args.database),
                  **({"core_database": sha256_file(args.core_database)} if args.core_database else {})}}
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


