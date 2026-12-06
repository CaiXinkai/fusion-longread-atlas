from __future__ import annotations

import unittest

from evaluation.build_high_noise_stress_set import build


def primary(number: int) -> dict:
    claim = {"claim_id": f"p{number}", "article_id": f"a{number}", "subject_id": f"G{number}|H{number}", "predicate": "DETECTED_IN", "object_text": "sample", "polarity": "AFFIRMED", "graph_layer": "PRIMARY_EVIDENCE", "evidence_sentence": f"G{number}-H{number} in cancer {number}."}
    return {"gold_id": f"P{number:02d}", "benchmark_eligible": True, "record_type": "PRIMARY_RELATION", "source_case": {"target": {"subject_id": claim["subject_id"], "display_object": f"cancer {number}"}, "claims": [claim]}}


def rejected(number: int) -> dict:
    p = {"claim_id": f"rp{number}", "article_id": f"ra{number}", "subject_id": "E|A", "predicate": "DETECTED_IN", "object_text": "NSCLC", "polarity": "AFFIRMED", "graph_layer": "PRIMARY_EVIDENCE", "evidence_sentence": "E-A in NSCLC."}
    a = {"claim_id": f"r{number}", "article_id": f"rb{number}", "subject_id": "E|A", "predicate": "REJECTED_CONTEXT_CANDIDATE", "object_text": "lymphoma", "polarity": "AFFIRMED", "graph_layer": "AUDIT_ONLY", "evidence_sentence": "lymphoma in a gene name."}
    return {"gold_id": f"R{number:02d}", "benchmark_eligible": True, "record_type": "REJECTED_CONTEXT", "source_case": {"claims": [p, a]}}


class HighNoiseStressSetTests(unittest.TestCase):
    def test_hides_labels_and_preserves_cluster_metadata(self):
        cases, report = build([primary(1), primary(2), *[rejected(i) for i in range(1, 3)]], case_count=10, distractors_per_case=2)
        self.assertEqual(len(cases), 10)
        self.assertEqual(report["independent_primary_clusters"], 2)
        self.assertNotIn("graph_layer", cases[0]["visible_evidence"][0])
        self.assertEqual(len(cases[0]["visible_evidence"]), 3)


if __name__ == "__main__":
    unittest.main()
