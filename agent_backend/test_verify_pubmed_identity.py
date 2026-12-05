from __future__ import annotations

import unittest

from evaluation.verify_pubmed_identity import verify_candidate


class PubmedIdentityTests(unittest.TestCase):
    def candidate(self, doi="10.old/example"):
        return {"id": "case-1", "source": {"article_id": "article:1", "claim_id": "claim:1", "pmid": "123", "doi": doi, "title": "Fusion detection in lung cancer"}}

    def test_correctable_doi_mismatch_requires_matching_title(self):
        record = verify_candidate(self.candidate(), lambda _: {"pmid": "123", "doi": "10.new/example", "title": "Fusion detection in lung cancer"})
        self.assertEqual(record["status"], "DOI_MISMATCH_CORRECTABLE")
        self.assertTrue(record["eligible_for_primary_or_gold"])
        self.assertEqual(record["corrected_doi"], "10.new/example")

    def test_title_mismatch_is_not_auto_corrected(self):
        record = verify_candidate(self.candidate(), lambda _: {"pmid": "123", "doi": "10.new/example", "title": "A different article entirely"})
        self.assertEqual(record["status"], "TITLE_MISMATCH")
        self.assertFalse(record["eligible_for_primary_or_gold"])

    def test_no_pubmed_doi_keeps_title_verified_record(self):
        record = verify_candidate(self.candidate(doi=None), lambda _: {"pmid": "123", "doi": None, "title": "Fusion detection in lung cancer"})
        self.assertEqual(record["status"], "IDENTITY_CONFIRMED")

    def test_punctuation_and_case_do_not_make_identical_titles_mismatch(self):
        record = verify_candidate(self.candidate(), lambda _: {"pmid": "123", "doi": "10.old/example", "title": "Fusion detection: in lung cancer."})
        self.assertEqual(record["status"], "IDENTITY_CONFIRMED")


if __name__ == "__main__":
    unittest.main()
