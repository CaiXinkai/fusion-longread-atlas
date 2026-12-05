from __future__ import annotations

import unittest

from bin.verify_article_identity import assess


class DailyIdentityGateTests(unittest.TestCase):
    def article(self, doi="10.old/example"):
        return {"article_id": "article:1", "pmid": "1", "doi": doi, "title": "A fusion in lung cancer"}

    def test_matching_pubmed_title_admits_and_corrects_doi(self):
        admitted, audit = assess(self.article(), {"title": "A fusion in lung cancer", "doi": "10.new/example"})
        self.assertEqual(audit["decision"], "ADMITTED")
        self.assertEqual(audit["reason"], "DOI_CORRECTED")
        self.assertEqual(admitted["doi"], "10.new/example")

    def test_mismatched_title_quarantines_before_claim_extraction(self):
        admitted, audit = assess(self.article(), {"title": "A different paper", "doi": "10.new/example"})
        self.assertIsNone(admitted)
        self.assertEqual(audit["reason"], "TITLE_MISMATCH")

    def test_missing_pmid_quarantines(self):
        source = self.article(); source["pmid"] = None
        admitted, audit = assess(source, None, "PMID_MISSING")
        self.assertIsNone(admitted)
        self.assertEqual(audit["reason"], "PUBMED_LOOKUP_FAILED")


if __name__ == "__main__":
    unittest.main()
