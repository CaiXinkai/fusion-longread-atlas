from __future__ import annotations

import unittest
from unittest.mock import patch
from pathlib import Path

from rag import neo4j_retriever
from rag.neo4j_retriever import Neo4jRAGRetriever, OllamaEmbedder


class Neo4jRAGUnitTests(unittest.TestCase):
    def test_typed_context_claims_supersede_legacy_free_text(self):
        records = [
            {"predicate": "DETECTED_IN", "polarity": "AFFIRMED",
             "evidence_sentence": "EWSR1-FLI1 was detected in head and neck cancer."},
            {"predicate": "DETECTED_IN", "polarity": "AFFIRMED", "object_type": "disease",
             "object_id": "DOID:3369", "object_text": "Ewing sarcoma", "cancer_type": "Ewing sarcoma",
             "gating_codes": "SAME_SENTENCE_FUSION_GROUNDED"},
        ]
        self.assertEqual(Neo4jRAGRetriever._positive_cancer_contexts(records, "EWSR1|FLI1"), ["Ewing sarcoma"])

    def test_catalogue_query_projects_typed_context_gate_fields(self):
        source = Path(neo4j_retriever.__file__).read_text(encoding="utf-8")
        self.assertIn("object_type:item.object_type", source)
        self.assertIn("gating_codes:item.gating_codes", source)
        self.assertIn("typed_context_claims", source)
        self.assertIn("Preserve all audited disease contexts", source)
        self.assertIn("c.object_type AS object_type", source)
        self.assertIn("c.gating_codes AS gating_codes", source)

    def test_embedder_retries_temporary_timeout(self):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return None

        responses = [TimeoutError(), Response()]

        def fake_urlopen(*_, **__):
            value = responses.pop(0)
            if isinstance(value, Exception):
                raise value
            return value

        with patch.dict("os.environ", {
            "RAG_EMBEDDING_RETRIES": "2",
            "RAG_EMBEDDING_RETRY_BACKOFF": "0",
        }), patch.object(neo4j_retriever, "urlopen", side_effect=fake_urlopen), \
                patch.object(neo4j_retriever.json, "load", return_value={"embeddings": [[1.0, 2.0]]}):
            vectors = OllamaEmbedder().embed(["fusion passage"])

        self.assertEqual(vectors, [[1.0, 2.0]])

    def test_reciprocal_rank_fusion_rewards_cross_retriever_matches(self):
        scores = {}
        Neo4jRAGRetriever._rrf([{"passage_id": "p1"}, {"passage_id": "p2"}], "vector", scores)
        Neo4jRAGRetriever._rrf([{"passage_id": "p2"}, {"passage_id": "p3"}], "fulltext", scores)
        self.assertGreater(scores["p2"]["rrf"], scores["p1"]["rrf"])
        self.assertEqual(scores["p2"]["modes"], {"vector", "fulltext"})

    def test_fulltext_parameter_does_not_collide_with_driver_query_argument(self):
        calls = []

        class Session:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return None

            def run(self, query, **parameters):
                calls.append((query, parameters))
                return []

        class Driver:
            def session(self, **_):
                return Session()

        class Embedder:
            def embed(self, _):
                return [[0.0, 1.0]]

        retriever = Neo4jRAGRetriever.__new__(Neo4jRAGRetriever)
        retriever.driver = Driver()
        retriever.database = "neo4j"
        retriever.embedder = Embedder()

        result = retriever.search("EML4-ALK resistance", "EML4|ALK", 5)

        self.assertEqual(result["passages"], [])
        self.assertIn("search_text", calls[1][1])
        self.assertNotIn("query", calls[1][1])
        self.assertGreater(calls[1][1]["index_limit"], calls[1][1]["limit"])
        self.assertIn("MAPS_TO_ATLAS", calls[1][0])

    def test_literature_catalog_parameter_does_not_collide_with_driver_query_argument(self):
        calls = []

        class Result(list):
            def single(self):
                return self[0] if self else None

        class Record(dict):
            def data(self):
                return dict(self)

        class Session:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return None

            def run(self, query, **parameters):
                calls.append((query, parameters))
                if "RETURN count(e) AS total" in query:
                    return Result([Record(total=1)])
                return Result([Record(
                    entity_id="fusion:eml4-alk", fusion_name="EML4--ALK",
                    normalized_id="EML4|ALK", article_count=1, evidence_count=1,
                    cancers=[], pathways=[], drugs=[],
                )])

        class Driver:
            def session(self, **_):
                return Session()

        retriever = Neo4jRAGRetriever.__new__(Neo4jRAGRetriever)
        retriever.driver = Driver()
        retriever.database = "neo4j"

        result = retriever.literature_fusions(query="EML4", limit=3)

        self.assertEqual(result["total"], 1)
        self.assertEqual(result["fusions"][0]["gene_pair_id"], "EML4|ALK")
        self.assertEqual(calls[0][1]["text_query"], "eml4")
        self.assertNotIn("query", calls[0][1])
        self.assertIn("CALL {", calls[0][0])
        self.assertNotIn(
            "OPTIONAL MATCH (a:Article)-[:MENTIONS]->(e)\n        OPTIONAL MATCH (:Article)-[:ASSERTS]",
            calls[0][0],
        )

    def test_historic_claim_text_contexts_are_literal_and_bounded(self):
        contexts = Neo4jRAGRetriever._source_text_contexts([
            "In non-small cell lung cancer, EML4--ALK activates ALK signaling and responded to crizotinib.",
        ])
        self.assertIn("non-small cell lung cancer", contexts["cancers"])
        self.assertIn("ALK signaling pathway (activated)", contexts["pathways"])
        self.assertEqual(contexts["drugs"], ["crizotinib"])

    def test_context_facets_normalize_schwannoma_and_exclude_generic_pathway(self):
        contexts = Neo4jRAGRetriever._source_text_contexts([
            "The SH3PXD2A-HTRA1 fusion was identified in vestibular schwannomas and activates the MAPK pathway.",
            "A downstream signaling pathway was also assessed.",
        ])
        self.assertEqual(contexts["cancers"], ["schwannoma"])
        self.assertEqual(contexts["pathways"], ["RAS/MAPK signaling pathway (activated)"])

    def test_context_facets_capture_explicit_unlisted_named_pathway(self):
        contexts = Neo4jRAGRetriever._source_text_contexts([
            "ACTA1 is inhibited by PAX3-FOXO1 through RhoA-MKL1-SRF signaling pathway."
        ])
        self.assertEqual(
            contexts["pathways"],
            ["RhoA-MKL1-SRF signaling pathway (regulation direction unclear)"],
        )

    def test_context_facets_exclude_negated_cancer_but_keep_positive_peer_context(self):
        contexts = Neo4jRAGRetriever._source_text_contexts([
            "Only one lung cancer sample tested positive, whereas none were detected in breast cancer cases."
        ])
        self.assertEqual(contexts["cancers"], ["lung cancer"])

    def test_context_facets_extract_pathway_from_source_title(self):
        contexts = Neo4jRAGRetriever._source_text_contexts([
            "ACTA1 is inhibited by PAX3-FOXO1 through RhoA-MKL1-SRF signaling pathway and impairs tumour growth."
        ])
        self.assertIn("RhoA-MKL1-SRF signaling pathway (regulation direction unclear)", contexts["pathways"])

    def test_context_facets_reject_generic_pathway_noise_and_merge_jak_variants(self):
        contexts = Neo4jRAGRetriever._source_text_contexts([
            "The signaling pathway, a targeted pathway, repair pathway, and oncogenic signaling pathway were discussed.",
            "The fusion activates the JAK2-STAT3 signaling pathway.",
            "An ALK inhibitor blocks the JAK-STAT signaling pathway.",
        ])
        self.assertEqual(contexts["pathways"], ["JAK-STAT signaling pathway (activated)"])

    def test_merge_contexts_uses_only_fusion_specific_titles(self):
        row = {
            "cancers": ["ovarian cancer"], "pathways": [], "drugs": [],
            "evidence_texts": ["BCR-ABL1 is an established fusion gene employed as a biomarker in leukemia."],
            "cancer_contexts": [
                {"predicate":"MENTIONED_IN", "evidence_sentence":"BCR-ABL1 is an established fusion gene employed as a biomarker in leukemia."},
                {"predicate":"DETECTED_IN", "evidence_sentence":"BCR-ABL1 was detected in chronic myeloid leukemia."},
            ],
            "article_titles": [
                "RNAseq-based meta-analyses revealed fusion events in liver, oral, and ovarian cancer.",
                "Repurposing primaquine via targeting BCR-ABL and Wnt/β-catenin pathway.",
            ],
        }
        Neo4jRAGRetriever._merge_catalogue_contexts(row, "BCR|ABL1")
        self.assertEqual(row["cancers"], ["leukemia"])
        self.assertEqual(row["pathways"], ["Wnt/β-catenin pathway (regulation direction unclear)"])

    def test_cancer_context_requires_direct_affirmative_fusion_evidence(self):
        records = [
            {"predicate":"MENTIONED_IN", "evidence_sentence":"Anaplastic Lymphoma Kinase-positive NSCLC treatment followed EML4-ALK discovery."},
            {"predicate":"DETECTED_IN", "evidence_sentence":"EML4-ALK was not detected in breast cancer."},
            {"predicate":"DETECTED_IN", "evidence_sentence":"EML4-ALK was detected in non-small cell lung cancer."},
        ]
        self.assertEqual(
            Neo4jRAGRetriever._positive_cancer_contexts(records, "EML4|ALK"),
            ["non-small cell lung cancer"],
        )

    def test_cancer_context_excludes_disease_word_inside_alk_full_name(self):
        records = [{
            "predicate": "DETECTED_IN",
            "evidence_sentence": "Anaplastic Lymphoma Kinase (ALK)-positive non-small cell lung cancer harbored EML4-ALK.",
        }]
        self.assertEqual(
            Neo4jRAGRetriever._positive_cancer_contexts(records, "EML4|ALK"),
            ["non-small cell lung cancer"],
        )

    def test_cancer_context_recognizes_rhabdomyosarcoma_in_direct_fusion_claim(self):
        records = [{
            "predicate": "DETECTED_IN",
            "evidence_sentence": (
                "The PAX3::FOXO1 fusion gene is a signature driver of "
                "fusion-positive rhabdomyosarcoma."
            ),
        }]
        self.assertEqual(
            Neo4jRAGRetriever._positive_cancer_contexts(records, "PAX3|FOXO1"),
            ["rhabdomyosarcoma"],
        )

    def test_cancer_context_recognizes_cml_in_direct_fusion_claim(self):
        """CML is an explicit disease abbreviation, not a generic co-mention."""
        records = [{
            "predicate": "DETECTED_IN",
            "evidence_sentence": (
                "Here, we identified a novel RUNX1::SNAI2 fusion gene in a "
                "patient with BCR::ABL1-positive CML."
            ),
        }]
        self.assertEqual(
            Neo4jRAGRetriever._positive_cancer_contexts(records, "RUNX1|SNAI2"),
            ["chronic myeloid leukemia"],
        )

    def test_cancer_context_normalizes_ewing_family_aliases(self):
        legacy_symbol_record = {
            "predicate": "DETECTED_IN",
            "evidence_sentence": (
                "The diagnosis of ESFT was confirmed by detecting EWS/FLI-1 fusion gene using RT-PCR."
            ),
        }
        self.assertEqual(
            Neo4jRAGRetriever._positive_cancer_contexts([legacy_symbol_record], "EWSR1|FLI1"),
            ["Ewing sarcoma"],
        )
        records = [
            {
                "predicate": "DETECTED_IN",
                "evidence_sentence": (
                    "The EWSR1-FLI1 fusion was identified in extraskeletal Ewing's sarcoma."
                ),
            },
            legacy_symbol_record,
            {
                "predicate": "DETECTED_IN",
                "evidence_sentence": "通过 RT-PCR 检出 EWS/FLI-1 融合基因，确诊为肾脏尤因肉瘤。",
            },
        ]
        self.assertEqual(
            Neo4jRAGRetriever._positive_cancer_contexts(records, "EWSR1|FLI1"),
            ["Ewing sarcoma"],
        )

    def test_cancer_context_rejects_negated_fusion_at_an_anatomic_site(self):
        records = [{
            "predicate": "DETECTED_IN",
            "polarity": "NEGATED",
            "evidence_sentence": (
                "The foot and lung lesions were positive for SYT/SSX, whereas "
                "the EWS/FLI1 transcript was not detected in either lesion."
            ),
        }]
        self.assertEqual(
            Neo4jRAGRetriever._positive_cancer_contexts(records, "EWSR1|FLI1"),
            [],
        )

    def test_cancer_context_preserves_cervical_pnet_without_calling_it_cervical_cancer(self):
        records = [{
            "predicate": "DETECTED_IN",
            "polarity": "AFFIRMED",
            "evidence_sentence": (
                "The EWS-FLI1 fusion gene confirmed the diagnosis of cervical PNET."
            ),
        }]
        self.assertEqual(
            Neo4jRAGRetriever._positive_cancer_contexts(records, "EWSR1|FLI1"),
            ["cervical PNET"],
        )

    def test_catalogue_merges_audited_ewsr1_flii_import_typo_only(self):
        rows = [
            {
                "entity_id": "fusion:correct", "fusion_name": "EWSR1--FLI1",
                "normalized_id": "EWSR1|FLI1", "article_ids": ["a1"],
                "claim_ids": ["c1"], "article_titles": [], "evidence_texts": [],
                "evidence_paragraphs": [], "cancer_contexts": [],
            },
            {
                "entity_id": "fusion:historic-typo", "fusion_name": "EWSR1--FLII",
                "normalized_id": "EWSR1|FLII", "article_ids": ["a2"],
                "claim_ids": ["c2"], "article_titles": [], "evidence_texts": [],
                "evidence_paragraphs": [], "cancer_contexts": [],
            },
            {
                "entity_id": "fusion:real-flii-partner", "fusion_name": "OTHER--FLII",
                "normalized_id": "OTHER|FLII", "article_ids": ["a3"],
                "claim_ids": ["c3"], "article_titles": [], "evidence_texts": [],
                "evidence_paragraphs": [], "cancer_contexts": [],
            },
        ]
        merged = Neo4jRAGRetriever._merge_catalogue_entities(rows)
        by_pair = {row["gene_pair_id"]: row for row in merged}
        self.assertEqual(set(by_pair), {"EWSR1|FLI1", "OTHER|FLII"})
        self.assertEqual(by_pair["EWSR1|FLI1"]["article_count"], 2)
        self.assertEqual(by_pair["EWSR1|FLI1"]["evidence_count"], 2)

    def test_cancer_context_uses_nearest_fusion_anchored_malignancy(self):
        records = [
            {
                "predicate": "DETECTED_IN",
                "evidence_sentence": (
                    "Malignant lymphoma complicated with lung adenocarcinoma "
                    "harboring EML4-ALK fusion gene in one individual is rare."
                ),
            },
            {
                "predicate": "DETECTED_IN",
                "evidence_sentence": (
                    "EML4-ALK (Echinoderm Microtubule-associated Protein like 4 "
                    "Anaplastic Lymphoma Receptor Tyrosine Kinase) fusion gene was presented."
                ),
            },
            {
                "predicate": "DETECTED_IN",
                "evidence_sentence": (
                    "ALK fusions occur in anaplastic lymphoma and non small cells "
                    "lung cancer with EML4-ALK fusion gene."
                ),
            },
        ]
        self.assertEqual(
            Neo4jRAGRetriever._positive_cancer_contexts(records, "EML4|ALK"),
            ["lung adenocarcinoma", "lung cancer"],
        )

    def test_pathway_facet_requires_visible_source_text(self):
        row = {
            "cancers": [],
            "pathways": ["PI3K/AKT signaling pathway"],
            "drugs": [],
            "evidence_texts": ["EML4-ALK activates ALK signaling pathway."],
            "evidence_paragraphs": [],
            "article_titles": [],
            "cancer_contexts": [],
        }
        Neo4jRAGRetriever._merge_catalogue_contexts(row, "EML4|ALK")
        self.assertEqual(row["pathways"], ["ALK signaling pathway (activated)"])

    def test_therapy_contexts_require_fusion_target_overlap(self):
        direct = ["crizotinib", "alectinib", "ceritinib", "brigatinib", "lorlatinib"]
        records = [
            {
                "predicate": "ASSOCIATED_WITH_DRUG_RESPONSE",
                "object_text": drug,
                "evidence_sentence": f"EML4-ALK-positive lung cancer responded to {drug}.",
            }
            for drug in direct
        ] + [
            {
                "predicate": "ASSOCIATED_WITH_DRUG_RESPONSE",
                "object_text": "imatinib",
                "evidence_sentence": "EML4-ALK was compared with BCR-ABL treatment using imatinib.",
            },
            {
                "predicate": "ASSOCIATED_WITH_DRUG_RESPONSE",
                "object_text": "osimertinib",
                "evidence_sentence": "EML4-ALK and EGFR mutations were considered for osimertinib treatment.",
            },
            {
                "predicate": "ASSOCIATED_WITH_DRUG_RESPONSE",
                "object_text": "chemotherapy",
                "evidence_sentence": "EML4-ALK-positive lung cancer received chemotherapy.",
            },
            {
                "predicate": "ASSOCIATED_WITH_DRUG_RESPONSE",
                "object_text": "pembrolizumab",
                "evidence_sentence": "EML4-ALK-positive lung cancer received pembrolizumab.",
            },
        ]
        directed, other = Neo4jRAGRetriever._therapy_contexts(records, "EML4|ALK")
        self.assertEqual(directed, direct)
        self.assertEqual(other, ["chemotherapy", "pembrolizumab"])

    def test_catalogue_filter_uses_normalized_context_labels(self):
        row = {"cancers": ["lung cancer"], "pathways": ["MAPK pathway (activated)"], "drugs": []}
        self.assertTrue(Neo4jRAGRetriever._matches_catalogue_filters(row, "肺癌", "激活", ""))


if __name__ == "__main__":
    unittest.main()

