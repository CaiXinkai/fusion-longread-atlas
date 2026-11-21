from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "analysis" / "pipeline" / "literature_knowledge" / "bin"
sys.path.insert(0, str(BIN))
MODULE_PATH = BIN / "neurosymbolic_extract_claims.py"
SPEC = importlib.util.spec_from_file_location("neurosymbolic_extract_claims", MODULE_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

from neurosymbolic_evidence import NeuralAssertion  # noqa: E402


class NeuralSymbolicClaimAdapterTests(unittest.TestCase):
    def test_grounded_assertion_uses_explicit_automatic_provenance(self):
        assertion = NeuralAssertion(
            article_id="article:1", subject_entity_id="fusion:eml4-alk",
            predicate="ASSOCIATED_WITH_DRUG_RESPONSE", object_text="alectinib",
            object_entity_id="drug:alectinib", polarity="AFFIRMED", certainty="MODERATE",
            discourse_role="AUTHOR_RESULT", evidence_type="THERAPEUTIC_RESPONSE",
            evidence_strength="ASSOCIATION_CANDIDATE",
            assertion_status="OBSERVED",
            evidence_quote="responded to alectinib", passage_id="passage:1",
            neural_confidence=0.85, model_name="test-model",
        )
        row = MODULE.assertion_to_claim_row(
            assertion,
            subject={"entity_type": "fusion", "label": "EML4--ALK", "normalized_id": "EML4|ALK"},
            passage={"passage_id": "passage:1", "text": "The patient responded to alectinib.",
                     "section_name": "Results", "source_scope": "FULL_TEXT"},
        )
        self.assertEqual(row["review_status"], "AUTO_NEURAL")
        self.assertEqual(row["evidence_state"], "AUTO_GROUNDED")
        self.assertEqual(row["subject_id"], "EML4|ALK")
        self.assertEqual(row["object_id"], "drug:alectinib")
        self.assertEqual(row["model_name"], "test-model")
        self.assertEqual(row["assertion_status"], "OBSERVED")

    def test_candidate_passages_caps_model_calls_per_article(self):
        mentions = [
            {"article_id": "article:1", "entity_id": "fusion:1", "sentence": f"Sentence {index}."}
            for index in range(4)
        ]
        passages = {"article:1": [
            {"passage_id": f"passage:{index}", "text": f"Sentence {index}."}
            for index in range(4)
        ]}
        pairs = MODULE.candidate_passages(mentions, passages, maximum_per_article=2)
        self.assertEqual(len(pairs), 2)

    def test_duplicate_neural_claims_are_collapsed_by_source_grounded_meaning(self):
        base = {
            "claim_id": "neural-claim:first", "article_id": "article:1",
            "subject_id": "SRF--FOXO1", "predicate": "ASSOCIATED_WITH_FUNCTION",
            "polarity": "AFFIRMED", "certainty": "HIGH",
            "discourse_role": "AUTHOR_RESULT",
            "evidence_sentence": "SRF::FOXO1 acted as a transcription factor.",
            "extractor_confidence": 0.80,
        }
        duplicate = {
            **base, "claim_id": "neural-claim:second", "subject_id": "SRF|FOXO1",
            "extractor_confidence": 0.95,
        }
        rows = MODULE.deduplicate_claims([base, duplicate])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["claim_id"], "neural-claim:second")


if __name__ == "__main__":
    unittest.main()
