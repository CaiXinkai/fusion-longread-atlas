"""Read-only hybrid full-text/vector retrieval with bounded graph expansion."""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class RAGConfigurationError(RuntimeError):
    pass


@dataclass(frozen=True)
class RetrievedPassage:
    passage_id: str
    score: float
    retrieval_modes: tuple[str, ...]
    article_id: str
    title: str
    doi: str | None
    pmid: str | None
    section_name: str
    text: str
    entities: list[dict[str, Any]]
    claims: list[dict[str, Any]]


class OllamaEmbedder:
    def __init__(self, base_url: str | None = None, model: str | None = None, timeout: float | None = None):
        self.base_url = (base_url or os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")).rstrip("/")
        if not self.base_url.startswith(("http://127.0.0.1:", "http://localhost:")):
            raise RAGConfigurationError("Embedding endpoint must be loopback-only")
        self.model = model or os.getenv("RAG_EMBEDDING_MODEL", "bge-m3")
        self.timeout = timeout or float(os.getenv("RAG_EMBEDDING_TIMEOUT", "120"))
        self.retries = max(1, int(os.getenv("RAG_EMBEDDING_RETRIES", "3")))
        self.retry_backoff = max(0.0, float(os.getenv("RAG_EMBEDDING_RETRY_BACKOFF", "5")))

    def embed(self, texts: list[str]) -> list[list[float]]:
        payload = json.dumps({"model": self.model, "input": texts}, ensure_ascii=False).encode("utf-8")
        request = Request(f"{self.base_url}/api/embed", data=payload,
                          headers={"Content-Type": "application/json"}, method="POST")
        result: dict[str, Any] | None = None
        last_error: Exception | None = None
        for attempt in range(1, self.retries + 1):
            try:
                with urlopen(request, timeout=self.timeout) as response:
                    result = json.load(response)
                break
            except (HTTPError, URLError, TimeoutError) as exc:
                last_error = exc
                retryable = not isinstance(exc, HTTPError) or exc.code == 429 or exc.code >= 500
                if attempt >= self.retries or not retryable:
                    raise RAGConfigurationError(
                        f"Embedding service unavailable after {attempt} attempt(s): {type(exc).__name__}"
                    ) from exc
                time.sleep(self.retry_backoff * attempt)
        if result is None:
            raise RAGConfigurationError("Embedding service returned no response") from last_error
        vectors = result.get("embeddings")
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise RAGConfigurationError("Embedding service returned an invalid response")
        return vectors


class Neo4jRAGRetriever:
    """Retrieve passages without exposing Cypher or database credentials to Skills."""

    def __init__(self, uri: str, username: str, password: str, database: str = "neo4j",
                 embedder: OllamaEmbedder | None = None):
        try:
            from neo4j import GraphDatabase
        except ImportError as exc:
            raise RAGConfigurationError("Install the neo4j Python driver to enable RAG") from exc
        if not uri.startswith(("bolt://127.0.0.1:", "bolt://localhost:", "neo4j://127.0.0.1:", "neo4j://localhost:")):
            raise RAGConfigurationError("Neo4j URI must be loopback-only")
        self.driver = GraphDatabase.driver(uri, auth=(username, password))
        self.database = database
        self.embedder = embedder or OllamaEmbedder()

    @classmethod
    def from_environment(cls) -> "Neo4jRAGRetriever":
        password = os.getenv("NEO4J_PASSWORD", "")
        if not password:
            raise RAGConfigurationError("NEO4J_PASSWORD is required")
        return cls(os.getenv("NEO4J_URI", "bolt://127.0.0.1:7687"),
                   os.getenv("NEO4J_USERNAME", "neo4j"), password,
                   os.getenv("NEO4J_DATABASE", "neo4j"))

    def close(self) -> None:
        self.driver.close()

    def status(self) -> dict[str, Any]:
        self.driver.verify_connectivity()
        with self.driver.session(database=self.database, default_access_mode="READ") as session:
            indexes = {record["name"]: record["state"] for record in session.run(
                "SHOW INDEXES YIELD name,state WHERE name IN ['passage_embedding','passage_fulltext'] RETURN name,state"
            )}
        return {"ready": all(indexes.get(name) == "ONLINE" for name in ("passage_embedding", "passage_fulltext")),
                "indexes": indexes, "embedding_model": self.embedder.model}

    @staticmethod
    def _rrf(rows: list[dict[str, Any]], mode: str, scores: dict[str, dict[str, Any]], k: int = 60) -> None:
        for rank, row in enumerate(rows, 1):
            passage_id = str(row["passage_id"])
            item = scores.setdefault(passage_id, {"rrf": 0.0, "modes": set()})
            item["rrf"] += 1.0 / (k + rank)
            item["modes"].add(mode)

    def search(self, query: str, gene_pair_id: str | None = None, top_k: int = 10) -> dict[str, Any]:
        query = query.strip()
        fulltext_terms = re.sub(r'[+\-!(){}\[\]^"~*?:\\/]|&&|\|\|', ' ', query)
        fulltext_terms = " ".join(fulltext_terms.split()) or query
        top_k = max(1, min(int(top_k), 20))
        candidate_limit = min(top_k * 5, 100)
        index_limit = min(max(candidate_limit * 20, 200), 2000) if gene_pair_id else candidate_limit
        vector = self.embedder.embed([query])[0]
        filters = {"gene_pair_id": gene_pair_id or "", "limit": candidate_limit,
                   "index_limit": index_limit}
        vector_query = """
        CALL db.index.vector.queryNodes('passage_embedding', $index_limit, $embedding)
        YIELD node, score
        WHERE $gene_pair_id = '' OR EXISTS {
          MATCH (node)<-[:HAS_PASSAGE]-(:Article)-[:MENTIONS]->(e:Entity)
          WHERE replace(e.normalized_id, '--', '|') = $gene_pair_id
             OR replace(e.label, '--', '|') = $gene_pair_id
             OR EXISTS {
               MATCH (e)-[:MAPS_TO_ATLAS]->(g:GenePair)
               WHERE g.gene_pair_id = $gene_pair_id
             }
        }
        RETURN node.passage_id AS passage_id, score ORDER BY score DESC LIMIT $limit
        """
        fulltext_query = """
        CALL db.index.fulltext.queryNodes('passage_fulltext', $search_text, {limit: $index_limit})
        YIELD node, score
        WHERE $gene_pair_id = '' OR EXISTS {
          MATCH (node)<-[:HAS_PASSAGE]-(:Article)-[:MENTIONS]->(e:Entity)
          WHERE replace(e.normalized_id, '--', '|') = $gene_pair_id
             OR replace(e.label, '--', '|') = $gene_pair_id
             OR EXISTS {
               MATCH (e)-[:MAPS_TO_ATLAS]->(g:GenePair)
               WHERE g.gene_pair_id = $gene_pair_id
             }
        }
        RETURN node.passage_id AS passage_id, score ORDER BY score DESC LIMIT $limit
        """
        with self.driver.session(database=self.database, default_access_mode="READ") as session:
            vector_rows = [record.data() for record in session.run(
                vector_query, embedding=vector, **filters)]
            text_rows = [record.data() for record in session.run(
                fulltext_query, search_text=fulltext_terms, **filters)]
            scores: dict[str, dict[str, Any]] = {}
            self._rrf(vector_rows, "vector", scores); self._rrf(text_rows, "fulltext", scores)
            ordered = sorted(scores, key=lambda key: (-scores[key]["rrf"], key))[:top_k]
            if not ordered:
                return {"query": query, "gene_pair_id": gene_pair_id, "passages": [], "scope": {"top_k": top_k}}
            detail_query = """
            UNWIND $ids AS passage_id
            MATCH (a:Article)-[:HAS_PASSAGE]->(p:Passage {passage_id: passage_id})
            CALL {
              WITH a OPTIONAL MATCH (a)-[:MENTIONS]->(e:Entity)
              RETURN collect(DISTINCT {entity_id:e.entity_id,label:e.label,entity_type:e.entity_type,normalized_id:e.normalized_id})[0..25] AS entities
            }
            CALL {
              WITH p OPTIONAL MATCH (c:Claim)-[:SUPPORTED_BY]->(p)
              RETURN collect(DISTINCT {claim_id:c.claim_id,predicate:c.predicate,evidence_type:c.evidence_type,polarity:c.polarity,
                assertion_status:c.assertion_status,graph_layer:c.graph_layer,validation_codes:c.validation_codes,
                evidence_state:c.evidence_state,extractor_name:c.extractor_name,subject_id:c.subject_id,
                object_id:c.object_id,object_text:c.object_text,review_status:c.review_status,
                evidence_sentence:c.evidence_sentence})[0..25] AS claims
            }
            CALL {
              WITH a OPTIONAL MATCH (a)-[:MENTIONS]->(:Entity)-[:MAPS_TO_ATLAS]->(g:GenePair)
              OPTIONAL MATCH (s:Sample)-[:OBSERVED_GENE_PAIR]->(g)
              WITH g,count(DISTINCT s) AS sample_count
              RETURN collect(DISTINCT {gene_pair_id:g.gene_pair_id,fusion_name:g.fusion_name,sample_count:sample_count})[0..10] AS atlas_context
            }
            RETURN p.passage_id AS passage_id,a.article_id AS article_id,a.title AS title,a.doi AS doi,a.pmid AS pmid,
              p.section_name AS section_name,p.text AS text,entities,claims,atlas_context
            """
            details = {record["passage_id"]: record.data() for record in session.run(detail_query, ids=ordered)}
        passages = []
        for passage_id in ordered:
            if passage_id not in details:
                continue
            item = details[passage_id]
            item["score"] = round(scores[passage_id]["rrf"], 8)
            item["retrieval_modes"] = sorted(scores[passage_id]["modes"])
            passages.append(item)
        return {"query": query, "gene_pair_id": gene_pair_id, "passages": passages,
                "scope": {"top_k": top_k, "candidate_limit_per_retriever": candidate_limit,
                          "index_scan_limit_per_retriever": index_limit,
                          "fusion_method": "reciprocal_rank_fusion", "graph_expansion": "article_entities_and_claims"}}

