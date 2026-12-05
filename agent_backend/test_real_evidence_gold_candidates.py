from __future__ import annotations

import unittest

from evaluation.build_real_evidence_gold_candidates import REVIEW_STATUS, select_candidates


class RealEvidenceCandidateTests(unittest.TestCase):
    def test_selects_only_strict_single_article_affirmed_candidate(self):
        rows = [{
            "fusion": "EML4--ALK", "claim_id": "claim:1", "predicate": "DETECTED_IN", "object_text": "non-small cell lung cancer",
            "evidence_sentence": "EML4-ALK was detected in non-small cell lung cancer.",
            "article_id": "article:1", "canonical_id": "pmid:1", "pmid": "1", "doi": "10.test/1", "title": "Test",
        }]
        cases = select_candidates(rows)
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0]["review_status"], REVIEW_STATUS)
        self.assertEqual(cases[0]["target"]["subject_id"], "EML4|ALK")
        self.assertEqual(cases[0]["expected_primary_article_ids"], ["article:1"])

    def test_excludes_negated_and_multisource_target(self):
        base = {
            "fusion": "EML4--ALK", "predicate": "DETECTED_IN", "object_text": "non-small cell lung cancer",
            "evidence_sentence": "EML4-ALK was detected in non-small cell lung cancer.",
            "canonical_id": "pmid:1", "pmid": "1", "doi": "10.test/1", "title": "Test",
        }
        negated = {**base, "claim_id": "claim:neg", "article_id": "article:neg", "evidence_sentence": "EML4-ALK was not detected in non-small cell lung cancer."}
        source_one = {**base, "claim_id": "claim:1", "article_id": "article:1"}
        source_two = {**base, "claim_id": "claim:2", "article_id": "article:2"}
        self.assertEqual(select_candidates([negated]), [])
        self.assertEqual(select_candidates([source_one, source_two]), [])


if __name__ == "__main__":
    unittest.main()
