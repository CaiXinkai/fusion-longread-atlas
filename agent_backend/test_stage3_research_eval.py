from __future__ import annotations

import unittest

from run_stage3_research_eval import evaluate


class Stage3ResearchEvaluationTests(unittest.TestCase):
    def test_offline_research_evaluation_passes(self):
        report = evaluate()
        self.assertEqual(report["status"], "passed")
        self.assertFalse(report["questions_or_answers_recorded"])
        self.assertTrue(all(item["passed"] for item in report["results"]))


if __name__ == "__main__":
    unittest.main()
