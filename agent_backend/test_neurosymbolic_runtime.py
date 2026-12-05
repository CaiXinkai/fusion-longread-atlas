from __future__ import annotations

import json
import unittest
from pathlib import Path

from hermes_runtime import HermesPlanner
from neurosymbolic_runtime import (
    CONCLUSION_CONFLICTING, CONCLUSION_INSUFFICIENT, CONCLUSION_PRIMARY,
    aggregate_conclusion_states, conclusion_state, constrain_answer,
    evidence_contract, filter_observations_for_synthesis,
)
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
        self.assertFalse(contract["direct_conclusion_permitted"])

    def test_conclusion_state_is_primary_only_for_article_anchored_primary_evidence(self):
        primary = {**self.primary, "subject_id": "EML4|ALK", "object_id": "DOID:3908", "article_id": "pmid:1"}
        contextual = {**primary, "claim_id": "context:1", "article_id": "pmid:2", "graph_layer": "CONTEXT_EVIDENCE"}
        target = {"subject_id": "EML4|ALK", "predicate": "DETECTED_IN", "object_id": "DOID:3908"}
        result = conclusion_state([primary, contextual], target)
        self.assertEqual(result["status"], CONCLUSION_PRIMARY)
        self.assertEqual(result["affirmed_article_ids"], ["pmid:1"])

    def test_counterfactual_removal_downgrades_unique_primary_to_insufficient(self):
        primary = {**self.primary, "subject_id": "EML4|ALK", "object_id": "DOID:3908", "article_id": "pmid:1"}
        target = {"subject_id": "EML4|ALK", "predicate": "DETECTED_IN", "object_id": "DOID:3908"}
        self.assertEqual(conclusion_state([primary], target)["status"], CONCLUSION_PRIMARY)
        self.assertEqual(conclusion_state([], target)["status"], CONCLUSION_INSUFFICIENT)

    def test_opposite_primary_evidence_makes_conclusion_conflicting(self):
        positive = {**self.primary, "subject_id": "EML4|ALK", "object_id": "DOID:3908", "article_id": "pmid:1"}
        negative = {**positive, "claim_id": "primary:2", "article_id": "pmid:2", "polarity": "NEGATED"}
        states = aggregate_conclusion_states([positive, negative])
        only = next(iter(states.values()))
        self.assertEqual(only["status"], CONCLUSION_CONFLICTING)

    def test_audit_claims_are_removed_before_synthesis_context(self):
        primary = {**self.primary, "evidence_sentence": "Eligible source sentence."}
        observations = [{"skill": "fusion-rag-search", "result": {"passages": [{
            "text": "Eligible source sentence. unsupported raw audit relation.",
            "claims": [primary, self.audit],
        }]}}]
        filtered = filter_observations_for_synthesis(observations)
        claims = filtered[0]["result"]["passages"][0]["claims"]
        self.assertEqual([claim["claim_id"] for claim in claims], ["primary:1"])
        passage = filtered[0]["result"]["passages"][0]
        self.assertEqual(passage["symbolic_audit_claims_excluded"], 1)
        self.assertNotIn("text", passage)
        self.assertEqual(passage["source_grounded_text"], "Eligible source sentence.")

    def test_unlayered_claim_is_auto_downgraded_and_raw_text_is_restricted(self):
        unlayered = {"claim_id": "legacy:1", "predicate": "ASSOCIATED_WITH_FUNCTION",
                     "object_text": "legacy unsupported relation"}
        observations = [{"skill": "fusion-rag-search", "result": {"passages": [{
            "text": "legacy unsupported relation in the raw paragraph.", "claims": [unlayered],
        }]}}]
        contract = evidence_contract([{"data": observations[0]["result"]}])
        self.assertEqual(contract["unlayered_claim_count"], 0)
        self.assertEqual(contract["audit_claim_count"], 1)
        self.assertEqual(contract["auto_downgraded_unlayered_claim_count"], 1)
        passage = filter_observations_for_synthesis(observations)[0]["result"]["passages"][0]
        self.assertEqual(passage["claims"], [])
        self.assertNotIn("text", passage)
        self.assertEqual(passage["symbolic_unlayered_claims_auto_downgraded"], 1)

    def test_constraint_is_deterministically_rendered(self):
        answer = constrain_answer("回答", {
            "has_layered_neural_claims": True, "direct_conclusion_permitted": False,
            "context_claim_count": 1, "audit_claim_count": 2, "primary_conflicts": [],
        }, "zh")
        self.assertIn("边界与局限", answer)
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
