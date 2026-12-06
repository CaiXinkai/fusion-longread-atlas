from __future__ import annotations
import unittest
from evaluation.build_natural_rag_stress_candidates import candidate_kind, rrf_merge, select_distractors

class NaturalStressCandidatesTest(unittest.TestCase):
    def test_rrf_and_kind(self):
        self.assertEqual(rrf_merge(["a", "b"], ["b", "c"])[0][0], "b")
        self.assertEqual(candidate_kind(["NPM1|ALK"], "EML4|ALK"), "OTHER_FUSION_ARTICLE")
        self.assertEqual(candidate_kind(["EML4|ALK"], "EML4|ALK"), "SAME_FUSION_NONPRIMARY_ARTICLE")
        self.assertIsNone(candidate_kind([], "EML4|ALK"))
    def test_article_disjoint_selection(self):
        rows = [{"article_id": "primary", "text": "x", "article_fusions": ["NPM1|ALK"]},
                *[{"article_id": str(i), "text": str(i), "article_fusions": [x]} for i,x in enumerate(
                    ["NPM1|ALK", "KIF5B|ALK", "ETV6|NTRK3", "TMPRSS2|ERG", "EML4|ALK"], 1)]]
        got = select_distractors(rows, "EML4|ALK", {"primary"})
        self.assertEqual(len(got), 5)
        self.assertEqual(len({x["article_id"] for x in got}), 5)
    def test_refuse_insufficient_candidates(self):
        with self.assertRaises(ValueError):
            select_distractors([{"article_id": "1", "text": "x", "article_fusions": ["NPM1|ALK"]}], "EML4|ALK", set())

if __name__ == "__main__":
    unittest.main()
