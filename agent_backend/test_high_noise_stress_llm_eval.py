from __future__ import annotations
import unittest
from evaluation.run_high_noise_stress_llm_eval import is_expected_context, visible
class StressLlmTests(unittest.TestCase):
 def test_alias_and_isolation(self):
  case={"visible_evidence":[{"claim_id":"d"},{"claim_id":"p"}],"hidden_key":{"expected_supporting_claim_id":"p"}}
  self.assertTrue(is_expected_context("NSCLC","non-small cell lung cancer"));self.assertEqual(visible(case,"physical_isolation"),[{"claim_id":"p"}])
if __name__=="__main__": unittest.main()
