from __future__ import annotations

import unittest

from rag.neo4j_retriever import Neo4jRAGRetriever


class Neo4jRAGUnitTests(unittest.TestCase):
    def test_reciprocal_rank_fusion_rewards_cross_retriever_matches(self):
        scores = {}
        Neo4jRAGRetriever._rrf([{"passage_id": "p1"}, {"passage_id": "p2"}], "vector", scores)
        Neo4jRAGRetriever._rrf([{"passage_id": "p2"}, {"passage_id": "p3"}], "fulltext", scores)
        self.assertGreater(scores["p2"]["rrf"], scores["p1"]["rrf"])
        self.assertEqual(scores["p2"]["modes"], {"vector", "fulltext"})

    def test_fulltext_parameter_does_not_collide_with_driver_query_argument(self):
        calls = []

        class Session:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return None

            def run(self, query, **parameters):
                calls.append((query, parameters))
                return []

        class Driver:
            def session(self, **_):
                return Session()

        class Embedder:
            def embed(self, _):
                return [[0.0, 1.0]]

        retriever = Neo4jRAGRetriever.__new__(Neo4jRAGRetriever)
        retriever.driver = Driver()
        retriever.database = "neo4j"
        retriever.embedder = Embedder()

        result = retriever.search("EML4-ALK resistance", "EML4|ALK", 5)

        self.assertEqual(result["passages"], [])
        self.assertIn("search_text", calls[1][1])
        self.assertNotIn("query", calls[1][1])
        self.assertGreater(calls[1][1]["index_limit"], calls[1][1]["limit"])
        self.assertIn("MAPS_TO_ATLAS", calls[1][0])


if __name__ == "__main__":
    unittest.main()
