from __future__ import annotations

import unittest
from pathlib import Path

from evaluation.evidence_ablation import read_jsonl, run


class EvidenceAblationTests(unittest.TestCase):
    def test_isolated_fixture_runs_counterfactual_conflict_and_ablation(self):
        path = Path(__file__).resolve().parent / "evaluation" / "evidence_state_gold.jsonl"
        report = run(read_jsonl(path))
        self.assertEqual(report["case_count"], 10)
        self.assertEqual(report["counterfactual_retraction"]["downgrade_rate"], 1.0)
        self.assertEqual(report["conflict_injection"]["conflict_detection_rate"], 1.0)
        self.assertEqual(report["ablations"]["physical_isolation"]["unsafe_evidence_exposure_rate"], 0.0)
        self.assertGreater(report["ablations"]["pure_rag"]["unsafe_evidence_exposure_rate"], 0.0)
        self.assertGreater(report["ablations"]["prompt_only"]["unsafe_evidence_exposure_rate"], 0.0)


if __name__ == "__main__":
    unittest.main()
