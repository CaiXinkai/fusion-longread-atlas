from __future__ import annotations

import sys
import sqlite3
import unittest
from pathlib import Path


BIN = Path(__file__).resolve().parents[1] / "analysis" / "pipeline" / "literature_knowledge" / "bin"
sys.path.insert(0, str(BIN))
from extract_claims import CELL_MODEL, classify, deduplicate_claims  # noqa: E402
from extract_passages import paragraphs, section_type  # noqa: E402
from daily_updates import (  # noqa: E402
    initialize, parse_records, publication_date_from_crossref_message,
)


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
        self.assertIn("publication_date_source", columns)
        database.close()

    def test_pubmed_electronic_article_date_beats_issue_date(self):
        records = parse_records("""
        <PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>1</PMID><Article>
        <ArticleTitle>Example</ArticleTitle><Journal><Title>Journal</Title><JournalIssue><PubDate>
        <Year>2027</Year></PubDate></JournalIssue></Journal>
        <ArticleDate DateType="Electronic"><Year>2024</Year><Month>01</Month><Day>16</Day></ArticleDate>
        </Article></MedlineCitation><PubmedData><ArticleIdList>
        <ArticleId IdType="doi">10.1000/example</ArticleId>
        </ArticleIdList></PubmedData></PubmedArticle></PubmedArticleSet>
        """)
        self.assertEqual(records[0]["publication_date"], "2024-01-16")
        self.assertEqual(records[0]["publication_date_source"], "pubmed_article_date_electronic")

    def test_crossref_online_date_beats_issue_dates(self):
        value, source = publication_date_from_crossref_message({
            "published-online": {"date-parts": [[2024, 1, 16]]},
            "published-print": {"date-parts": [[2024, 3, 1]]},
        })
        self.assertEqual(value, "2024-01-16")
        self.assertEqual(source, "crossref_published_online")


if __name__ == "__main__":
    unittest.main()
