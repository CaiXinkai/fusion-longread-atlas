from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path


BIN = Path(__file__).resolve().parents[1] / "analysis" / "pipeline" / "literature_knowledge" / "bin"
sys.path.insert(0, str(BIN))
from neurosymbolic_evidence import (  # noqa: E402
    NeuralSymbolicExtractor,
    aggregate_assertions,
    parse_neural_assertions,
)


class FakeClient:
    model_name = "test-neural-extractor"

    def chat(self, messages, response_schema):
        self.messages = messages
        self.response_schema = response_schema
        return json.dumps({"assertions": [{
            "predicate": "ASSOCIATED_WITH_DRUG_RESPONSE",
            "object_text": "alectinib",
            "polarity": "AFFIRMED",
            "certainty": "MODERATE",
            "discourse_role": "AUTHOR_RESULT",
            "evidence_type": "THERAPEUTIC_RESPONSE",
            "evidence_strength": "ASSOCIATION_CANDIDATE",
            "assertion_status": "OBSERVED",
            "evidence_quote": "responded to alectinib",
            "confidence": 0.82,
        }]})


class NeuralSymbolicEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.entities = [
            {"entity_id": "fusion:eml4-alk", "label": "EML4--ALK", "normalized_id": "EML4|ALK"},
            {"entity_id": "drug:alectinib", "label": "Alectinib", "normalized_id": None},
        ]
        self.passage = "The patient with EML4-ALK responded to alectinib."

    def test_model_output_is_source_grounded_and_canonicalized(self):
        rows = NeuralSymbolicExtractor(FakeClient()).extract(
            article_id="pmid:1",
            subject_entity_id="fusion:eml4-alk",
            subject_label="EML4--ALK",
            passage=self.passage,
            passage_id="passage:1",
            entities=self.entities,
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].object_entity_id, "drug:alectinib")
        self.assertEqual(rows[0].predicate, "ASSOCIATED_WITH_DRUG_RESPONSE")

    def test_ungrounded_model_quote_is_dropped_without_content_rules(self):
        raw = json.dumps({"assertions": [{
            "predicate": "ASSOCIATED_WITH_FUNCTION",
            "object_text": "proliferation",
            "polarity": "AFFIRMED",
            "certainty": "HIGH",
            "discourse_role": "AUTHOR_RESULT",
            "evidence_type": "FUNCTIONAL_ASSAY",
            "evidence_strength": "DIRECT_EXPERIMENT_CANDIDATE",
            "assertion_status": "OBSERVED",
            "evidence_quote": "causes proliferation",
            "confidence": 0.99,
        }]})
        rows = parse_neural_assertions(
            raw, article_id="pmid:1", subject_entity_id="fusion:eml4-alk",
            passage=self.passage, passage_id="passage:1", entities=self.entities,
            model_name="test",
        )
        self.assertEqual(rows, [])

    def test_aggregation_keeps_conflicting_polarities(self):
        positive = parse_neural_assertions(json.dumps({"assertions": [{
            "predicate": "ASSOCIATED_WITH_DRUG_RESPONSE", "object_text": "alectinib",
            "polarity": "AFFIRMED", "certainty": "HIGH",
            "discourse_role": "AUTHOR_RESULT", "evidence_type": "THERAPEUTIC_RESPONSE",
            "evidence_strength": "ASSOCIATION_CANDIDATE",
            "assertion_status": "OBSERVED",
            "evidence_quote": "responded to alectinib", "confidence": 0.9,
        }]}), article_id="pmid:1", subject_entity_id="fusion:eml4-alk",
            passage=self.passage, passage_id="passage:1", entities=self.entities, model_name="test")[0]
        negative = parse_neural_assertions(json.dumps({"assertions": [{
            "predicate": "ASSOCIATED_WITH_DRUG_RESPONSE", "object_text": "alectinib",
            "polarity": "NEGATED", "certainty": "HIGH",
            "discourse_role": "AUTHOR_RESULT", "evidence_type": "THERAPEUTIC_RESPONSE",
            "evidence_strength": "ASSOCIATION_CANDIDATE",
            "assertion_status": "OBSERVED",
            "evidence_quote": "responded to alectinib", "confidence": 0.8,
        }]}), article_id="pmid:2", subject_entity_id="fusion:eml4-alk",
            passage=self.passage, passage_id="passage:2", entities=self.entities, model_name="test")[0]
        summary = aggregate_assertions([positive, negative])
        self.assertEqual(summary[0]["evidence_state"], "AUTO_CONFLICTING")
        self.assertEqual(summary[0]["independent_article_count"], 2)
        self.assertEqual(summary[0]["polarity_counts"], {"AFFIRMED": 1, "NEGATED": 1})

    def test_fusion_discovery_requires_an_exact_source_quote(self):
        client = FakeClient()
        client.chat = lambda messages, response_schema: json.dumps({"fusions": [{
            "left_gene": "EML4", "right_gene": "ALK",
            "evidence_quote": "EML4-ALK responded to alectinib", "confidence": 0.91,
        }]})
        rows = NeuralSymbolicExtractor(client).discover_fusions(
            article_id="pmid:1", passage=self.passage, passage_id="passage:1",
        )
        self.assertEqual([(row.left_gene_text, row.right_gene_text) for row in rows], [("EML4", "ALK")])

    def test_fusion_discovery_drops_ungrounded_candidate(self):
        raw = json.dumps({"fusions": [{
            "left_gene": "EML4", "right_gene": "ALK",
            "evidence_quote": "ALK fusion caused resistance", "confidence": 0.91,
        }]})
        from neurosymbolic_evidence import parse_neural_fusion_mentions
        rows = parse_neural_fusion_mentions(
            raw, article_id="pmid:1", passage=self.passage,
            passage_id="passage:1", model_name="test",
        )
        self.assertEqual(rows, [])


if __name__ == "__main__":
    unittest.main()
