from __future__ import annotations

import sys
import unittest
import json
from pathlib import Path


PIPELINE = Path(__file__).resolve().parents[1] / "analysis" / "pipeline" / "literature_knowledge"
sys.path.insert(0, str(PIPELINE / "bin"))
from context_admission import admit, find_candidates, load_terms  # noqa: E402
from backfill_neo4j_context_claims import SOURCE_CLAIMS_QUERY, context_rows  # noqa: E402


TERMS = load_terms(PIPELINE / "resources" / "context_ontology.tsv")


def evaluate(sentence: str, fusion: str):
    match = __import__("re").search(__import__("re").escape(fusion), sentence, __import__("re").I)
    return admit(sentence, match.start(), match.end(), find_candidates(sentence, TERMS))


class ContextAdmissionTests(unittest.TestCase):
    def test_cml_is_normalized_when_directly_tied_to_fusion(self):
        accepted, _ = evaluate("Here, we identified RUNX1::SNAI2 in a patient with BCR::ABL1-positive CML.", "RUNX1::SNAI2")
        self.assertIn(("chronic myeloid leukemia", "DOID:8552"), [(x.term.label, x.term.ontology_id) for x in accepted])

    def test_evidence_span_and_ewing_normalization_are_preserved(self):
        sentence = "The EWSR1-FLI1 fusion defines Ewing sarcoma."
        accepted, _ = evaluate(sentence, "EWSR1-FLI1")
        candidate = next(x for x in accepted if x.term.label == "Ewing sarcoma")
        self.assertEqual(sentence[candidate.start:candidate.end], "Ewing sarcoma")
        self.assertEqual(candidate.term.ontology_id, "DOID:3369")

    def test_alk_expansion_does_not_create_lymphoma_context(self):
        accepted, audit = evaluate("EML4-ALK (Echinoderm Microtubule-associated Protein like 4 Anaplastic Lymphoma Kinase) was detected.", "EML4-ALK")
        self.assertFalse(any(x.term.label == "lymphoma" for x in accepted))
        self.assertFalse(any(x.get("label") == "lymphoma" and x["decision"] == "ACCEPT" for x in audit))

    def test_ewsr1_fli1_gene_full_names_do_not_create_disease_contexts(self):
        sentence = "The Ewing sarcoma breakpoint region 1 and Friend leukemia virus integration 1 genes form EWSR1-FLI1."
        accepted, audit = evaluate(sentence, "EWSR1-FLI1")
        self.assertFalse(accepted)
        self.assertIn("GENE_NAME_DISEASE_TOKEN", {item["reason_code"] for item in audit})

    def test_ewsr1_fli1_gene_full_name_without_virus_does_not_create_leukemia_context(self):
        sentence = (
            "Peripheral-type PNET featuring Ewing sarcoma breakpoint region 1-Friend leukemia "
            "integration 1 (EWSR1-FLI1) fusion transcript was confirmed by sequencing."
        )
        accepted, audit = evaluate(sentence, "EWSR1-FLI1")
        self.assertFalse(any(item.term.label == "leukemia" for item in accepted))
        self.assertIn("GENE_NAME_DISEASE_TOKEN", {item["reason_code"] for item in audit})

    def test_negated_cancer_is_rejected(self):
        accepted, audit = evaluate("EML4-ALK was not detected in non-small cell lung cancer.", "EML4-ALK")
        self.assertFalse(accepted)
        self.assertIn("NEGATED_CONTEXT", {x["reason_code"] for x in audit})

    def test_comorbid_lymphoma_is_rejected_but_lung_adenocarcinoma_kept(self):
        sentence = "Malignant lymphoma complicated with lung adenocarcinoma harboring EML4-ALK is rare."
        accepted, audit = evaluate(sentence, "EML4-ALK")
        self.assertIn("lung adenocarcinoma", {x.term.label for x in accepted})
        self.assertIn("COMORBID_OR_HISTORY_CONTEXT", {x["reason_code"] for x in audit})

    def test_reference_to_leukemia_analysis_is_not_an_eml4_alk_cancer_context(self):
        sentence = (
            "Detection of EML4-ALK and other ALK fusion genes in lung cancer: "
            "a lesson from the leukemia fusion gene analysis."
        )
        accepted, audit = evaluate(sentence, "EML4-ALK")
        self.assertIn("lung cancer", {item.term.label for item in accepted})
        self.assertNotIn("leukemia", {item.term.label for item in accepted})
        self.assertIn("REFERENCE_OR_COMPARISON_CONTEXT", {item["reason_code"] for item in audit})

    def test_arms_method_is_not_alveolar_rhabdomyosarcoma(self):
        sentence = "ARMS showed 27 cases with EML4-ALK fusion gene mutation."
        accepted, audit = evaluate(sentence, "EML4-ALK")
        self.assertFalse(any(item.term.label == "alveolar rhabdomyosarcoma" for item in accepted))
        self.assertIn("AMBIGUOUS_DISEASE_ABBREVIATION", {item["reason_code"] for item in audit})

    def test_coordinate_disease_list_does_not_propagate_relation_to_earlier_conjunct(self):
        sentence = (
            "The fusion proteins from the ALK gene have been identified in "
            "oncohaematology malignancies including ALK positive anaplastic "
            "lymphoma large cell and non small cells lung cancer with EML4-ALK fusion gene."
        )
        accepted, audit = evaluate(sentence, "EML4-ALK")
        self.assertIn("lung cancer", {item.term.label for item in accepted})
        self.assertNotIn("lymphoma", {item.term.label for item in accepted})
        self.assertIn("NO_DIRECT_FUSION_DISEASE_RELATION", {item["reason_code"] for item in audit})

    def test_generic_unmapped_pathway_is_not_a_candidate(self):
        accepted, _ = evaluate("EML4-ALK activates a repair pathway.", "EML4-ALK")
        self.assertFalse(accepted)

    def test_misdiagnosed_tumour_is_rejected(self):
        accepted, audit = evaluate("Initially misdiagnosed as rhabdomyosarcoma, EWSR1-FLI1 was confirmed.", "EWSR1-FLI1")
        self.assertFalse(accepted)
        self.assertIn("MISDIAGNOSIS_OR_DIFFERENTIAL_CONTEXT", {item["reason_code"] for item in audit})

    def test_versioned_gold_set(self):
        gold = PIPELINE / "evaluation" / "context_admission_gold.jsonl"
        for line in gold.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            accepted, audit = evaluate(row["sentence"], row["fusion"])
            accepted_ids = {item.term.ontology_id for item in accepted}
            reasons = {item["reason_code"] for item in audit if item["decision"] == "REJECT"}
            self.assertTrue(set(row.get("expected_accept", [])).issubset(accepted_ids), row["id"])
            self.assertTrue(set(row.get("expected_reject_reason", [])).issubset(reasons), row["id"])

    def test_targeted_backfill_keeps_audit_and_rejects_negative_context(self):
        records = [{"claim_id": "claim:source", "article_id": "a", "article_canonical_id": "pmid:1",
                    "subject_entity_id": "fusion:ewsr1-fli1", "evidence_type": "SAMPLE_DETECTION",
                    "evidence_sentence": "EWSR1-FLI1 was not detected in lung cancer."}]
        claims, audit = context_rows(records, "EWSR1|FLI1", TERMS)
        self.assertEqual(claims, [])
        self.assertIn("NEGATED_CONTEXT", {row["reason_code"] for row in audit})

    def test_backfill_query_binds_claim_to_its_asserting_article(self):
        self.assertIn("(a:Article)-[:ASSERTS]->(c:Claim)-[:ABOUT]->(e:Entity)", SOURCE_CLAIMS_QUERY)


if __name__ == "__main__":
    unittest.main()
