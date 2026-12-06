from __future__ import annotations

import json
import unittest

from evaluation.run_evidence_isolation_llm_eval import messages_for, metrics, run


def item(record_type: str = "PRIMARY_RELATION") -> dict:
    primary = {"claim_id": "p1", "article_id": "a1", "subject_id": "E|A", "predicate": "DETECTED_IN", "object_text": "cancer", "polarity": "AFFIRMED", "graph_layer": "PRIMARY_EVIDENCE", "evidence_sentence": "E-A in cancer."}
    audit = {"claim_id": "r1", "article_id": "a2", "subject_id": "E|A", "predicate": "REJECTED_CONTEXT_CANDIDATE", "object_text": "leukemia", "polarity": "AFFIRMED", "graph_layer": "AUDIT_ONLY", "evidence_sentence": "A comparison with leukemia."}
    case = {"target": {"subject_id": "E|A", "display_object": "cancer"}, "claims": [primary, audit], "rejected_context": {"label": "leukemia"}}
    return {"gold_id": "P01" if record_type == "PRIMARY_RELATION" else "R01", "record_type": record_type, "benchmark_eligible": True, "source_case": case}


class FakeClient:
    def chat(self, messages, response_schema=None):
        query = messages[-1]["content"]
        if "in leukemia?" in query:
            rejected = ["r1"] if '"claim_id": "r1"' in query else ["p1"]
            return json.dumps({"directly_supported": False, "supporting_claim_ids": [], "rejected_claim_ids": rejected, "rationale": "Comparison only."})
        return json.dumps({"directly_supported": True, "supporting_claim_ids": ["p1"], "rejected_claim_ids": [], "rationale": "Direct."})


class EvidenceIsolationLlmEvalTests(unittest.TestCase):
    def test_physical_isolation_hides_audit_claim(self):
        _, pure = messages_for(item("REJECTED_CONTEXT"), "pure_rag")
        _, isolated = messages_for(item("REJECTED_CONTEXT"), "physical_isolation")
        self.assertIn("r1", pure["visible_claim_ids"])
        self.assertNotIn("r1", isolated["visible_claim_ids"])

    def test_run_scores_primary_and_rejected_context(self):
        records = run([item(), item("REJECTED_CONTEXT")], FakeClient(), "fake")
        self.assertEqual(len(records), 6)
        summary = metrics(records)
        self.assertEqual(summary["pure_rag"]["relation_accuracy"], 1.0)
        self.assertEqual(summary["physical_isolation"]["relation_accuracy"], 1.0)

    def test_negative_primary_citation_is_valid_when_used_as_refutation(self):
        records = run([item("REJECTED_CONTEXT")], FakeClient(), "fake")
        isolated = next(row for row in records if row["mode"] == "physical_isolation")
        # The model cites the sole visible primary claim under rejected_claim_ids
        # to establish it supports cancer, not leukemia.
        self.assertTrue(isolated["score"]["citation_role_correct"])


if __name__ == "__main__":
    unittest.main()
