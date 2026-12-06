from __future__ import annotations

import unittest

from evaluation.build_gold_annotation_sheet import render


class GoldAnnotationSheetTests(unittest.TestCase):
    def test_renders_primary_and_rejected_tasks(self):
        primary = [{"id": "real-a", "target": {"subject_id": "A|B", "display_object": "cancer"}, "source": {"title": "Title", "pmid": "1", "doi": "10/x", "evidence_sentence": "A-B in cancer."}}]
        contrast = [{"id": "contrast-a", "target": {"subject_id": "A|B", "display_object": "cancer"}, "rejected_context": {"label": "lymphoma", "reason_code": "GENE_NAME_DISEASE_TOKEN", "original_source_claim_id": "claim:1", "evidence_sentence": "lymphoma is in the gene name."}}]
        page = render(primary, contrast)
        self.assertIn("P01", page)
        self.assertIn("R01", page)
        self.assertIn("ACCEPT_PRIMARY", page)
        self.assertIn("CONFIRM_REJECT", page)


if __name__ == "__main__":
    unittest.main()
