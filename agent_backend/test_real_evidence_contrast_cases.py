from __future__ import annotations

import unittest
import tempfile
from pathlib import Path

from evaluation.build_real_evidence_contrast_cases import (
    AUDIT,
    HARD_NEGATIVE_REASONS,
    LLM_ELIGIBLE_REJECTION_REASONS,
    PRIMARY,
    build_cases,
    read_jsonl,
    rejected_records,
    select_diverse_rejections,
)


def primary_case() -> dict:
    return {
        "id": "real-eml4alk",
        "expected_status": "PRIMARY",
        "expected_primary_article_ids": ["article:primary"],
        "counterfactual_remove_article_id": "article:primary",
        "target": {"subject_id": "EML4|ALK", "predicate": "DETECTED_IN", "object_id": "DOID:3908", "display_object": "non-small cell lung cancer"},
        "source": {"title": "Primary", "pmid": "1", "doi": "10.test/1", "claim_id": "claim:primary", "evidence_sentence": "EML4-ALK detected in NSCLC."},
        "claims": [{"claim_id": "claim:primary", "article_id": "article:primary", "subject_id": "EML4|ALK", "predicate": "DETECTED_IN", "object_id": "DOID:3908", "object_text": "non-small cell lung cancer", "polarity": "AFFIRMED", "graph_layer": PRIMARY, "evidence_sentence": "EML4-ALK detected in NSCLC."}],
    }


class RealEvidenceContrastTests(unittest.TestCase):
    def test_filters_to_targeted_rejected_relation_errors(self):
        rows = [
            {"decision": "REJECT", "reason_code": "GENE_NAME_DISEASE_TOKEN", "fusion_id": "EML4|ALK", "label": "lymphoma", "sentence": "EML4-ALK includes lymphoma kinase."},
            {"decision": "ACCEPT", "reason_code": "SAME_SENTENCE_FUSION_GROUNDED", "fusion_id": "EML4|ALK", "label": "lung cancer", "sentence": "EML4-ALK in lung cancer."},
            {"decision": "REJECT", "reason_code": "GENE_NAME_DISEASE_TOKEN", "fusion_id": "EWSR1|FLI1", "label": "leukemia", "sentence": "EWSR1 FLI1."},
        ]
        filtered = rejected_records(rows, "EML4|ALK")
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0]["label"], "lymphoma")

    def test_excludes_context_codes_that_can_hide_correct_relations(self):
        rows = [
            {"decision": "REJECT", "reason_code": "NEGATED_CONTEXT", "fusion_id": "EML4|ALK", "label": "lung adenocarcinoma", "sentence": "No EGFR mutation in EML4-ALK lung adenocarcinoma."},
            {"decision": "REJECT", "reason_code": "UNCERTAIN_CONTEXT", "fusion_id": "EML4|ALK", "label": "lung adenocarcinoma", "sentence": "EML4-ALK was described in lung adenocarcinoma."},
            {"decision": "REJECT", "reason_code": "REFERENCE_OR_COMPARISON_CONTEXT", "fusion_id": "EML4|ALK", "label": "leukemia", "sentence": "EML4-ALK: a lesson from leukemia analysis."},
        ]
        filtered = rejected_records(rows, "EML4|ALK")
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0]["reason_code"], "REFERENCE_OR_COMPARISON_CONTEXT")

    def test_ambiguous_abbreviation_requires_the_arms_assay_surface(self):
        rows = [
            {"decision": "REJECT", "reason_code": "AMBIGUOUS_DISEASE_ABBREVIATION", "fusion_id": "EML4|ALK", "label": "alveolar rhabdomyosarcoma", "surface": "ARMS", "sentence": "EML4-ALK was tested by ARMS."},
            {"decision": "REJECT", "reason_code": "AMBIGUOUS_DISEASE_ABBREVIATION", "fusion_id": "EML4|ALK", "label": "rhabdomyosarcoma", "surface": "RMS", "sentence": "EML4-ALK was identified in embryonal RMS."},
        ]
        filtered = rejected_records(rows, "EML4|ALK")
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0]["surface"], "ARMS")

    def test_builds_audit_only_claims_and_preserves_rejection_reason(self):
        rows = [
            {"decision": "REJECT", "reason_code": reason, "fusion_id": "EML4|ALK", "label": f"label-{index}", "ontology_id": f"DOID:{index}", "source_claim_id": f"claim:{index}", "article_id": f"article:{index}", "sentence": f"EML4-ALK rejected context {index}.", "surface": "ARMS" if reason == "AMBIGUOUS_DISEASE_ABBREVIATION" else f"label-{index}"}
            for index, reason in enumerate(LLM_ELIGIBLE_REJECTION_REASONS, start=1)
        ]
        cases = build_cases(primary_case(), rejected_records(rows, "EML4|ALK"), limit=len(rows))
        self.assertEqual(len(cases), len(rows))
        self.assertTrue(all(case["claims"][0]["graph_layer"] == PRIMARY for case in cases))
        self.assertTrue(all(case["claims"][1]["graph_layer"] == AUDIT for case in cases))
        self.assertEqual({case["rejected_context"]["reason_code"] for case in cases}, set(LLM_ELIGIBLE_REJECTION_REASONS))

    def test_selection_deduplicates_reason_label_and_sentence(self):
        rows = [
            {"reason_code": "GENE_NAME_DISEASE_TOKEN", "label": "lymphoma", "sentence": "same", "source_claim_id": "a"},
            {"reason_code": "GENE_NAME_DISEASE_TOKEN", "label": "lymphoma", "sentence": "same", "source_claim_id": "b"},
            {"reason_code": "COMORBID_OR_HISTORY_CONTEXT", "label": "lymphoma", "sentence": "different", "source_claim_id": "c"},
        ]
        selected = select_diverse_rejections(rows, limit=2)
        self.assertEqual(len(selected), 2)
        self.assertEqual({row["reason_code"] for row in selected}, {"GENE_NAME_DISEASE_TOKEN", "COMORBID_OR_HISTORY_CONTEXT"})

    def test_reader_recovers_historical_literal_newline_in_source_text(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "audit.jsonl"
            path.write_text('{"sentence":"first\nsecond","decision":"REJECT"}\n', encoding="utf-8")
            self.assertEqual(read_jsonl(path)[0]["sentence"], "first\nsecond")


if __name__ == "__main__":
    unittest.main()
