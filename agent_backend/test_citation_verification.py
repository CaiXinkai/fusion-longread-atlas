from __future__ import annotations

import unittest

from citation_verification import verify_and_sanitize


class CitationVerificationTests(unittest.TestCase):
    def setUp(self):
        self.outputs = [{"data": {"passages": [
            {"doi": "10.1000/alpha", "pmid": "11111111", "text": "alpha claim"},
            {"doi": "10.1000/beta", "pmid": "22222222", "text": "beta claim"},
        ]}}]

    def test_keeps_verified_identifier_pair(self):
        answer, report = verify_and_sanitize("结果（DOI 10.1000/alpha；PMID 11111111）。", self.outputs)
        self.assertIn("10.1000/alpha", answer)
        self.assertFalse(report["degraded"])
        self.assertEqual(report["verified_identifier_count"], 2)

    def test_removes_hallucinated_identifier_without_model_repair(self):
        answer, report = verify_and_sanitize("结果（DOI 10.1000/missing；PMID 99999999）。", self.outputs)
        self.assertNotIn("10.1000/missing", answer)
        self.assertNotIn("99999999", answer)
        self.assertTrue(report["degraded"])
        self.assertEqual(report["hallucinated_identifier_count"], 2)

    def test_strips_model_authored_external_markdown_link(self):
        answer, report = verify_and_sanitize(
            "候选证据 [svg](https://www.sci-hub.vg/10.1000/alpha)。",
            self.outputs,
        )
        self.assertNotIn("sci-hub", answer)
        self.assertNotIn("[svg]", answer)
        self.assertTrue(report["degraded"])
        self.assertEqual(report["removed_external_link_count"], 1)

    def test_removes_incorrect_doi_pmid_pair(self):
        answer, report = verify_and_sanitize("结果（DOI 10.1000/alpha；PMID 22222222）。", self.outputs)
        self.assertNotIn("10.1000/alpha", answer)
        self.assertNotIn("22222222", answer)
        self.assertTrue(report["degraded"])
        self.assertEqual(report["mismatched_pair_count"], 1)


if __name__ == "__main__":
    unittest.main()
