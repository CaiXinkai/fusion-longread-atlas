from __future__ import annotations

import unittest

from run_stage4_graph_eval import evaluate


class Stage4GraphEvaluationTests(unittest.TestCase):
    def test_graph_boundary_evaluation_passes(self):
        result = evaluate()
        self.assertEqual(result["status"], "passed")
        self.assertFalse(result["questions_or_answers_recorded"])


if __name__ == "__main__":
    unittest.main()
