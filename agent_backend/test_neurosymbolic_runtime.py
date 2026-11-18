from __future__ import annotations

import json
import unittest
from pathlib import Path

from hermes_runtime import HermesPlanner
from neurosymbolic_runtime import constrain_answer, evidence_contract, filter_observations_for_synthesis
from skill_executor import SkillRegistry


SKILLS = Path(__file__).resolve().parent / "skills"


class NeuralSymbolicRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.primary = {
            "claim_id": "primary:1", "predicate": "DETECTED_IN", "polarity": "AFFIRMED",
            "object_text": "cohort", "graph_layer": "PRIMARY_EVIDENCE",
        }
        self.audit = {
            "claim_id": "audit:1", "predicate": "ASSOCIATED_WITH_FUNCTION", "polarity": "AFFIRMED",
            "object_text": "unsupported", "graph_layer": "AUDIT_ONLY",
        }

    def test_contract_separates_layers_and_preserves_primary_conflict(self):
        negative = {**self.primary, "claim_id": "primary:2", "polarity": "NEGATED"}
        contract = evidence_contract([{"data": {"passages": [{"claims": [self.primary, negative, self.audit]}]}}])
        self.assertEqual(contract["primary_claim_count"], 2)
        self.assertEqual(contract["audit_claim_count"], 1)
        self.assertEqual(len(contract["primary_conflicts"]), 1)

    def test_audit_claims_are_removed_before_synthesis_context(self):
        observations = [{"skill": "fusion-rag-search", "result": {"passages": [{"claims": [self.primary, self.audit]}]}}]
        filtered = filter_observations_for_synthesis(observations)
        claims = filtered[0]["result"]["passages"][0]["claims"]
        self.assertEqual([claim["claim_id"] for claim in claims], ["primary:1"])
        self.assertEqual(filtered[0]["result"]["passages"][0]["symbolic_audit_claims_excluded"], 1)

    def test_constraint_is_deterministically_rendered(self):
        answer = constrain_answer("回答", {
            "has_layered_neural_claims": True, "direct_conclusion_permitted": False,
            "context_claim_count": 1, "audit_claim_count": 2, "primary_conflicts": [],
        }, "zh")
        self.assertIn("神经符号证据约束", answer)
        self.assertIn("2 条本体不匹配记录", answer)

    def test_synthesis_prompt_excludes_audit_claim_and_includes_contract(self):
        class Client:
            def __init__(self): self.messages = []
            def chat(self, messages, schema):
                self.messages = messages
                return '{"answer":"受控回答"}'
        client = Client()
        planner = HermesPlanner(SkillRegistry(SKILLS), client)
        planner.final_synthesis("问题", "zh", [], [{
            "skill": "fusion-rag-search", "result": {"passages": [{"claims": [self.primary, self.audit]}]}
        }])
        payload = json.loads(client.messages[-1]["content"])
        rendered = json.dumps(payload, ensure_ascii=False)
        self.assertIn("neurosymbolic_evidence_contract", payload)
        self.assertNotIn("unsupported", rendered)
        self.assertIn("PRIMARY_EVIDENCE", rendered)

    def test_planning_prompt_excludes_audit_claim_and_includes_contract(self):
        class Client:
            def __init__(self): self.messages = []
            def chat(self, messages, schema):
                self.messages = messages
                return '{"action":"clarify","skill":null,"arguments":{},"purpose":"scope","answer":"请说明范围"}'
        client = Client()
        planner = HermesPlanner(SkillRegistry(SKILLS), client)
        planner.next_action("问题", "zh", [], [{
            "skill": "fusion-rag-search", "result": {"passages": [{"claims": [self.primary, self.audit]}]}
        }], 1)
        payload = json.loads(client.messages[-1]["content"])
        rendered = json.dumps(payload, ensure_ascii=False)
        self.assertIn("neurosymbolic_evidence_contract", payload)
        self.assertNotIn("unsupported", rendered)


if __name__ == "__main__":
    unittest.main()
