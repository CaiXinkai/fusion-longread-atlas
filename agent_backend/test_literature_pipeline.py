from __future__ import annotations

import sys
import unittest
from pathlib import Path


BIN = Path(__file__).resolve().parents[1] / "analysis" / "pipeline" / "literature_knowledge" / "bin"
sys.path.insert(0, str(BIN))
from extract_claims import classify  # noqa: E402
from extract_passages import paragraphs, section_type  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
