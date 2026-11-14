# PC-FRIA Neo4j RAG architecture

## Storage roles

- The versioned SQLite databases remain the authoritative release and audit layer.
- Neo4j is a rebuildable projection used for graph traversal, full-text search and vector search.
- The language model never receives Neo4j credentials or arbitrary Cypher access.
- `fusion-rag-search` can only call the reviewed, read-only `/api/v1/rag/search` endpoint.

## Retrieval pipeline

1. Normalize an optional direction-preserving gene-pair identifier.
2. Embed the scientific question with the configured local Ollama embedding model.
3. Query `passage_embedding` and `passage_fulltext` independently.
4. Fuse both ranked lists with reciprocal-rank fusion.
5. Fetch the selected passages and expand their article, entity and paragraph-linked Claim neighborhood.
6. Return bounded passage text, DOI/PMID, extraction type, polarity and review status.
7. Let the existing Hermes runtime combine the RAG evidence with Atlas observations and deterministic literature summaries.

Vector similarity, graph proximity and automatic Claim classification remain retrieval aids. They do not prove mechanism, pathogenicity, clinical actionability or absence of contradictory studies.

## Graph projection

```text
(KnowledgeRelease)-[:CONTAINS]->(Article)-[:HAS_PASSAGE]->(Passage)
                                      |-[:MENTIONS]->(Entity)
                                      |-[:ASSERTS]->(Claim)-[:ABOUT]->(Entity)
                                      |                    `-[:SUPPORTED_BY]->(Passage)
                                      `-[:REPORTS_RELATION]->(ExtractedRelation)
                                                               |-[:SUBJECT]->(Entity)
                                                               `-[:OBJECT]->(Entity)
```

## Operational boundary

Neo4j Bolt and Browser ports bind only to loopback. The Data API owns the Neo4j driver and performs fixed, parameterized Cypher queries. The Skill subprocess receives only the internal Data API URL and token. Set `RAG_ENABLED=false` to remove the RAG Skill from planning without affecting existing SQLite-backed queries.
