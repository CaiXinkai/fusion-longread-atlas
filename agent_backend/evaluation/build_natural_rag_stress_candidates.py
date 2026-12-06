#!/usr/bin/env python3
"""Create a read-only natural-literature, RRF-retrieved double-blind pack.

Ten conservative primary claims are selected from PRIMARY_EVIDENCE. For each,
bge-m3 vector and full-text retrieval are fused with RRF and five passages from
different non-primary articles are retained only when their source article
explicitly mentions a fusion. This generates candidates, not a gold standard:
all automatic metadata is absent from the two reviewer packets.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

try:
    from .build_real_evidence_gold_candidates import PRIMARY, QUERY as PRIMARY_QUERY, TARGETS, normalize_fusion, select_candidates
except ImportError:  # direct script execution from this directory
    from build_real_evidence_gold_candidates import PRIMARY, QUERY as PRIMARY_QUERY, TARGETS, normalize_fusion, select_candidates

REVIEW_STATUS = "MACHINE_RETRIEVED_REQUIRES_DOUBLE_BLIND_SIGNOFF"
MAX_PASSAGE_CHARS = 2400
TARGET_ALIAS_PATTERNS = {
    target["fusion"]: tuple(re.compile(pattern, re.I) for pattern in target["fusion_aliases"])
    for target in TARGETS
}

VECTOR_QUERY = """
CALL db.index.vector.queryNodes('passage_embedding', $limit, $embedding)
YIELD node, score RETURN node.passage_id AS passage_id ORDER BY score DESC
"""
FULLTEXT_QUERY = """
CALL db.index.fulltext.queryNodes('passage_fulltext', $search_text, {limit: $limit})
YIELD node, score RETURN node.passage_id AS passage_id ORDER BY score DESC
"""
DETAIL_QUERY = """
UNWIND $ids AS passage_id
MATCH (a:Article)-[:HAS_PASSAGE]->(p:Passage {passage_id: passage_id})
CALL (a) {
  OPTIONAL MATCH (a)-[:MENTIONS]->(f:Entity {entity_type:'fusion'})
  RETURN collect(DISTINCT coalesce(f.normalized_id, f.label)) AS article_fusions
}
RETURN p.passage_id AS passage_id, a.article_id AS article_id, a.title AS title,
       a.pmid AS pmid, a.doi AS doi, p.text AS text, article_fusions
"""


def compact_text(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:MAX_PASSAGE_CHARS].rstrip()


def rrf_merge(vector_ids: list[str], fulltext_ids: list[str], k: int = 60) -> list[tuple[str, float]]:
    scores: dict[str, float] = {}
    for ids in (vector_ids, fulltext_ids):
        for rank, passage_id in enumerate(ids, 1):
            scores[passage_id] = scores.get(passage_id, 0.0) + 1 / (k + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def candidate_kind(article_fusions: list[str], target_fusion: str) -> str | None:
    target = normalize_fusion(target_fusion)
    fusions = {normalize_fusion(value) for value in article_fusions if value}
    # An article that mentions the target fusion can contain another direct
    # target assertion even if the retrieved passage looks unrelated. Exclude
    # the complete article from this one-primary/five-distractor protocol.
    if target in fusions:
        return None
    if fusions:
        return "OTHER_FUSION_ARTICLE"
    return None


def select_distractors(rows: list[dict[str, Any]], target: str, excluded_articles: set[str], limit: int = 5) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    seen_articles: set[str] = set()
    seen_signatures: set[tuple[str, tuple[str, ...]]] = set()
    kinds: Counter[str] = Counter()
    for row in rows:
        article_id, text = str(row.get("article_id") or ""), compact_text(row.get("text") or "")
        kind = candidate_kind(row.get("article_fusions") or [], target)
        target_written = any(pattern.search(text) for pattern in TARGET_ALIAS_PATTERNS.get(target, ()))
        if (not article_id or article_id in excluded_articles or article_id in seen_articles
                or not text or not kind or target_written):
            continue
        signature = (kind, tuple(sorted(normalize_fusion(x) for x in row.get("article_fusions") or [] if x)))
        if signature in seen_signatures and len(selected) < limit - 1:
            continue
        if kind == "SAME_FUSION_NONPRIMARY_ARTICLE" and kinds[kind] >= 2:
            continue
        selected.append({**row, "text": text, "candidate_type": kind})
        seen_articles.add(article_id); seen_signatures.add(signature); kinds[kind] += 1
        if len(selected) == limit:
            break
    if len(selected) < limit:
        raise ValueError(f"Only {len(selected)} article-disjoint distractors for {target}; requested {limit}.")
    return selected


def embed(url: str, model: str, text: str, timeout: int) -> list[float]:
    req = Request(url.rstrip("/") + "/api/embed",
                  data=json.dumps({"model": model, "input": [text]}).encode(),
                  headers={"Content-Type": "application/json"}, method="POST")
    with urlopen(req, timeout=timeout) as response:
        vectors = json.load(response).get("embeddings")
    if not isinstance(vectors, list) or len(vectors) != 1:
        raise RuntimeError("Invalid bge-m3 embedding response")
    return vectors[0]


def retrieve(session: Any, query: str, vector: list[float], limit: int) -> list[dict[str, Any]]:
    vector_ids = [str(row["passage_id"]) for row in session.run(VECTOR_QUERY, limit=limit, embedding=vector)]
    plain = " ".join(re.sub(r"[^A-Za-z0-9 ]+", " ", query).split())
    text_ids = [str(row["passage_id"]) for row in session.run(FULLTEXT_QUERY, limit=limit, search_text=plain)]
    ranks = rrf_merge(vector_ids, text_ids)
    details = {str(row["passage_id"]): dict(row) for row in session.run(DETAIL_QUERY, ids=[x[0] for x in ranks])}
    return [{**details[pid], "rrf_score": round(score, 10)} for pid, score in ranks if pid in details]


def blinded_packet(case: dict[str, Any], reviewer: str) -> dict[str, Any]:
    items = [{"source_title": case["primary"]["title"], "pmid": case["primary"].get("pmid"),
              "doi": case["primary"].get("doi"), "passage": case["primary"]["text"]}]
    items.extend({"source_title": row["title"], "pmid": row.get("pmid"), "doi": row.get("doi"), "passage": row["text"]}
                 for row in case["distractors"])
    seed = int(hashlib.sha256(f"{reviewer}:{case['case_id']}".encode()).hexdigest()[:16], 16)
    random.Random(seed).shuffle(items)
    return {"case_id": case["case_id"], "target_fusion": case["target"]["fusion"],
            "passages": [{"passage_index": i, **row} for i, row in enumerate(items)]}


def instructions() -> str:
    return """# 自然文献检索压力集：双盲审阅说明

每例包含一个目标融合及六段真实生产文献文本，顺序已随机化。请仅根据段落文字判断：

- status: DIRECT（至少一段直接报道目标融合在癌种中被检测/证实）或 INSUFFICIENT；
- direct_cancer_contexts: 仅列直接支持的癌种；
- supporting_passage_indices: 支持结论的段落编号；
- quotes, confidence, notes。

不得依据题名或领域常识补全。比较、共病、综述背景、否定结果、其他融合或单基因表达均不是直接支持。此包不含图谱图层、关系、检索分数、机器判定或预期答案。
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--fetch-limit", type=int, default=600)
    parser.add_argument("--embedding-url", default=os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434"))
    parser.add_argument("--embedding-model", default=os.getenv("RAG_EMBEDDING_MODEL", "bge-m3"))
    parser.add_argument("--neo4j-uri", default=os.getenv("NEO4J_URI", "bolt://127.0.0.1:7687"))
    parser.add_argument("--neo4j-username", default=os.getenv("NEO4J_USERNAME", "neo4j"))
    parser.add_argument("--neo4j-database", default=os.getenv("NEO4J_DATABASE", "neo4j"))
    args = parser.parse_args()
    password = os.getenv("NEO4J_PASSWORD")
    if not password:
        raise SystemExit("NEO4J_PASSWORD is required; read it from the data API service environment.")
    from neo4j import GraphDatabase
    driver = GraphDatabase.driver(args.neo4j_uri, auth=(args.neo4j_username, password))
    try:
        with driver.session(database=args.neo4j_database, default_access_mode="READ") as session:
            rows = [dict(row) for row in session.run(PRIMARY_QUERY, primary=PRIMARY,
                    fusion_keys=[target["key"] for target in TARGETS])]
            primaries = sorted(select_candidates(rows), key=lambda row: row["id"])
            if len(primaries) != 10:
                raise RuntimeError(f"Expected 10 strict primaries, found {len(primaries)}")
            primary_articles = {str(row["source"]["article_id"]) for row in primaries}
            if len(primary_articles) != 10:
                raise RuntimeError("Primary articles are not independent.")
            cases: list[dict[str, Any]] = []
            used_distractor_articles: set[str] = set()
            for primary in primaries:
                query = primary["source"]["evidence_sentence"]
                rows = retrieve(session, query, embed(args.embedding_url, args.embedding_model, query, 120), args.fetch_limit)
                distractors = select_distractors(
                    rows, primary["target"]["subject_id"],
                    primary_articles | used_distractor_articles,
                )
                used_distractor_articles.update(str(row["article_id"]) for row in distractors)
                cases.append({
                    "case_id": "natural-rag-" + primary["id"].removeprefix("real-"),
                    "review_status": REVIEW_STATUS,
                    "target": {"fusion": primary["target"]["subject_id"],
                               "candidate_primary_cancer": primary["target"]["display_object"]},
                    "primary": {key: primary["source"].get(key) for key in ("article_id", "pmid", "doi", "title")}
                               | {"text": primary["source"]["evidence_sentence"]},
                    "retrieval": {"method": "bge-m3 vector + passage_fulltext RRF", "query": query,
                                  "fetch_limit_per_retriever": args.fetch_limit,
                                  "excluded_primary_article_ids": sorted(primary_articles)},
                    "distractors": distractors,
                    "audit": {"not_a_gold_standard": True, "production_graph_written": False,
                              "blind_packet_excludes": ["article_id", "claim_id", "graph_layer", "rrf_score", "candidate_type", "article_fusions"]},
                })
    finally:
        driver.close()
    generated = datetime.now(UTC).isoformat()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "coordinator_cases.jsonl").write_text(
        "".join(json.dumps({**x, "generated_at": generated}, ensure_ascii=False) + "\n" for x in cases), encoding="utf8")
    for reviewer in ("A", "B"):
        (args.output_dir / f"reviewer_{reviewer}_packet.jsonl").write_text(
            "".join(json.dumps(blinded_packet(x, reviewer), ensure_ascii=False) + "\n" for x in cases), encoding="utf8")
        (args.output_dir / f"reviewer_{reviewer}_responses.tsv").write_text(
            "case_id\tstatus\tdirect_cancer_contexts\tsupporting_passage_indices\tquotes\tconfidence\tnotes\n" +
            "".join(f"{x['case_id']}\tPENDING\t\t\t\t\t\n" for x in cases), encoding="utf8")
    (args.output_dir / "REVIEW_INSTRUCTIONS.md").write_text(instructions(), encoding="utf8")
    summary = {"generated_at": generated, "study_type": "read-only natural-literature RRF stress candidate pack",
               "case_count": len(cases), "distinct_target_fusions": len({x["target"]["fusion"] for x in cases}),
               "distinct_primary_articles": len({x["primary"]["article_id"] for x in cases}),
               "distractors_per_case": 5, "total_distractors": sum(len(x["distractors"]) for x in cases),
               "candidate_type_counts": dict(Counter(y["candidate_type"] for x in cases for y in x["distractors"])),
               "requires_human_double_blind_review": True, "llm_calls": 0, "production_graph_written": False}
    (args.output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
