from __future__ import annotations

import sys
import unittest
from pathlib import Path


BIN = Path(__file__).resolve().parents[1] / "analysis" / "pipeline" / "literature_knowledge" / "bin"
sys.path.insert(0, str(BIN))
from validate_neural_claims import validate_claim  # noqa: E402


class NeuralClaimValidationTests(unittest.TestCase):
    def test_admits_observed_sample_detection_to_primary_evidence(self):
        claim, audit = validate_claim({
            "claim_id": "claim:1", "predicate": "DETECTED_IN",
            "evidence_type": "SAMPLE_DETECTION", "assertion_status": "OBSERVED",
        })
        self.assertEqual(claim["graph_layer"], "PRIMARY_EVIDENCE")
        self.assertEqual(claim["evidence_state"], "AUTO_GROUNDED")
        self.assertEqual(audit["validation_code"], "ONTOLOGY_ADMITTED")

    def test_routes_incompatible_relation_evidence_pair_to_audit_only(self):
        claim, audit = validate_claim({
            "claim_id": "claim:2", "predicate": "ASSOCIATED_WITH_FUNCTION",
            "evidence_type": "SAMPLE_DETECTION", "assertion_status": "OBSERVED",
        })
        self.assertEqual(claim["graph_layer"], "AUDIT_ONLY")
        self.assertEqual(claim["evidence_state"], "AUTO_INELIGIBLE")
        self.assertEqual(audit["validation_code"], "INVALID_PREDICATE_EVIDENCE_COMBINATION")

    def test_routes_therapy_hypothesis_to_context_instead_of_response_evidence(self):
        claim, audit = validate_claim({
            "claim_id": "claim:3", "predicate": "THERAPEUTIC_RELEVANCE_CANDIDATE",
            "evidence_type": "THERAPEUTIC_RESPONSE", "assertion_status": "HYPOTHESIS",
        })
        self.assertEqual(claim["graph_layer"], "CONTEXT_EVIDENCE")
        self.assertEqual(claim["evidence_state"], "AUTO_CONTEXTUAL")
        self.assertEqual(audit["validation_code"], "ONTOLOGY_CONTEXT_ONLY")

    def test_routes_interpretive_clinical_conclusion_to_context(self):
        claim, audit = validate_claim({
            "claim_id": "claim:4", "predicate": "ASSOCIATED_WITH_CLINICAL_CONTEXT",
            "evidence_type": "CLINICAL_ASSOCIATION", "assertion_status": "INTERPRETIVE",
        })
        self.assertEqual(claim["graph_layer"], "CONTEXT_EVIDENCE")
        self.assertEqual(audit["validation_code"], "ONTOLOGY_CONTEXT_ONLY")

    def test_legacy_source_grounded_claim_derives_status_from_discourse_role(self):
        claim, audit = validate_claim({
            "claim_id": "claim:5", "predicate": "DETECTED_IN",
            "evidence_type": "SAMPLE_DETECTION", "discourse_role": "AUTHOR_RESULT",
        })
        self.assertEqual(claim["assertion_status"], "OBSERVED")
        self.assertEqual(claim["graph_layer"], "PRIMARY_EVIDENCE")
        self.assertIn("ASSERTION_STATUS_INFERRED_FROM_DISCOURSE_ROLE", claim["validation_codes"])
        self.assertTrue(audit["inferred_legacy_status"])


if __name__ == "__main__":
    unittest.main()
