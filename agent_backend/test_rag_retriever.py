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


if __name__ == "__main__":
    unittest.main()
