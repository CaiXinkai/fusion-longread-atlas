from __future__ import annotations

import unittest

from answer_grounding import verify_answer_grounding


def outputs(status: str | None = None):
    data = {"claims": [{
        "claim_id": "claim:ok", "article_id": "article:1", "passage_id": "passage:1",
        "predicate": "DETECTED_IN", "graph_layer": "PRIMARY_EVIDENCE",
    }]}
    if status:
        data["sequence_validation"] = {"status": status, "fasta_artifact": "fusion.fa"}
    return [{"data": data}]


class AnswerGroundingTests(unittest.TestCase):
    def test_maps_valid_claim_to_source(self):
        answer, report = verify_answer_grounding("检测到该融合。[Claim ID: claim:ok]", outputs())
        self.assertEqual(answer, "检测到该融合。[Claim ID: claim:ok]")
        self.assertEqual(report["statement_claim_map"][0]["article_id"], "article:1")
        self.assertEqual(report["invalid_claim_reference_count"], 0)

    def test_downgrades_unknown_claim_reference(self):
        answer, report = verify_answer_grounding("该融合有响应。[Claim ID: claim:made-up]", outputs())
        self.assertIn("待核验（不作为结论）", answer)
        self.assertNotIn("claim:made-up", answer)
        self.assertTrue(report["degraded"])

    def test_downgrades_unmapped_literature_assertion(self):
        answer, report = verify_answer_grounding("细胞系实验显示该药物可抑制生长。", outputs())
        self.assertIn("待核验（不作为结论）", answer)
        self.assertEqual(report["unsupported_statement_count"], 1)

    def test_blocks_sequence_claim_when_upstream_is_unavailable(self):
        answer, report = verify_answer_grounding("该转录本保留完整激酶区。", outputs())
        self.assertIn("暂不可用", answer)
        self.assertEqual(report["sequence_validation_status"], "UNAVAILABLE")
        self.assertEqual(report["sequence_assertion_blocked_count"], 1)

    def test_allows_sequence_claim_only_when_explicitly_verified(self):
        answer, report = verify_answer_grounding("该转录本保留完整激酶区。", outputs("VERIFIED"))
        self.assertIn("保留完整激酶区", answer)
        self.assertEqual(report["sequence_validation_artifacts"], ["fusion.fa"])


if __name__ == "__main__":
    unittest.main()
