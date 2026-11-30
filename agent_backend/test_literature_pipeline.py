from __future__ import annotations

import sys
import sqlite3
import unittest
import tempfile
from pathlib import Path


BIN = Path(__file__).resolve().parents[1] / "analysis" / "pipeline" / "literature_knowledge" / "bin"
sys.path.insert(0, str(BIN))
from extract_claims import CELL_MODEL, classify, deduplicate_claims  # noqa: E402
from extract_passages import paragraphs, section_type  # noqa: E402
from daily_updates import initialize  # noqa: E402
from extract_case_image_evidence import extract_article_figures  # noqa: E402


class LiteratureUnderstandingPipelineTests(unittest.TestCase):
    def test_outcome_word_alone_is_not_a_functional_experiment(self):
        result = classify("EML4-ALK is associated with proliferation in lung cancer.", "INTRODUCTION")
        self.assertNotEqual(result[3], "FUNCTIONAL_ASSAY")

    def test_intervention_and_outcome_form_functional_candidate(self):
        result = classify("Knockdown of EML4-ALK reduced cell proliferation.", "RESULTS")
        self.assertEqual(result[3], "FUNCTIONAL_ASSAY")
        self.assertEqual(result[2], "AUTHOR_RESULT")

    def test_section_controls_discourse_role(self):
        self.assertEqual(classify("BCR-ABL1 was detected by PCR.", "METHODS")[2], "METHOD")
        self.assertEqual(classify("BCR-ABL1 was detected in our cohort.", "DISCUSSION")[2], "AUTHOR_CONCLUSION")

    def test_passages_are_bounded_and_section_typed(self):
        self.assertEqual(section_type("Materials and methods"), "METHODS")
        self.assertGreaterEqual(len(paragraphs("A sentence. " * 1000, max_chars=200)), 2)

    def test_duplicate_claims_from_multiple_mentions_are_collapsed(self):
        base = {
            "article_id": "article:1", "subject_id": "BCR--ABL1", "predicate": "DETECTED_IN",
            "polarity": "AFFIRMED", "certainty": "HIGH", "discourse_role": "AUTHOR_RESULT",
            "evidence_sentence": "BCR::ABL1 was detected.", "extractor_confidence": 0.8,
        }
        duplicate = {**base, "claim_id": "claim:2", "subject_id": "BCR|ABL1", "extractor_confidence": 0.9}
        rows = deduplicate_claims([{**base, "claim_id": "claim:1"}, duplicate])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["claim_id"], "claim:2")

    def test_generic_cells_do_not_imply_a_cell_line(self):
        self.assertIsNone(CELL_MODEL.search("malignant myeloid cells have a survival advantage"))
        self.assertIsNotNone(CELL_MODEL.search("the experiment used K562 cells"))

    def test_daily_index_supports_chinese_titles(self):
        database = sqlite3.connect(":memory:")
        initialize(database)
        columns = {row[1] for row in database.execute("PRAGMA table_info(daily_paper)")}
        self.assertIn("title_zh", columns)
        database.close()

    def test_case_image_uses_license_resolved_during_acquisition(self):
        """PMC licensing added by acquisition must survive image extraction."""
        xml = """<article><fig id=\"f1\"><label>Figure 1</label><caption>
        <p>H&amp;E staining of EML4-ALK-positive tumour tissue.</p>
        </caption></fig></article>"""
        article = {"article_id": "article:pmid:1", "license": None, "pmcid": None}
        manifest = {"license": "CC BY 4.0", "pmcid": "PMC123"}
        fusions = [{"entity_id": "fusion:eml4-alk", "normalized_id": "EML4|ALK"}]
        with tempfile.TemporaryDirectory() as tmpdir:
            document = Path(tmpdir) / "article.xml"
            document.write_text(xml, encoding="utf-8")
            rows = extract_article_figures(article, manifest, document, fusions)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["license"], "CC BY 4.0")
        self.assertEqual(
            rows[0]["source_url"],
            "https://pmc.ncbi.nlm.nih.gov/articles/PMC123/#f1",
        )


if __name__ == "__main__":
    unittest.main()
