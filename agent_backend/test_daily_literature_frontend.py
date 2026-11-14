from __future__ import annotations

import unittest
from pathlib import Path


DOCS = Path(__file__).resolve().parents[1] / "docs"


class DailyLiteratureFrontendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (DOCS / "index.html").read_text(encoding="utf-8")
        cls.javascript = (DOCS / "app.js").read_text(encoding="utf-8")
        cls.css = (DOCS / "styles.css").read_text(encoding="utf-8")
        cls.api = (DOCS.parent / "agent_backend" / "app.py").read_text(encoding="utf-8")

    def test_uses_only_global_language_switch(self):
        self.assertNotIn("data-daily-lang", self.html)
        self.assertNotIn("daily-language", self.html)

    def test_summaries_are_visible_without_expanding_details(self):
        self.assertIn('<article class="daily-paper">', self.javascript)
        self.assertNotIn('<details class="daily-paper">', self.javascript)

    def test_fetches_more_only_at_scroll_sentinel(self):
        self.assertIn("IntersectionObserver", self.javascript)
        self.assertIn("limit=20&offset=", self.javascript)
        self.assertIn("dailyLiteratureSentinel", self.javascript)

    def test_groups_papers_under_date_headings(self):
        self.assertIn('class="daily-date-group"', self.javascript)
        self.assertIn('class="daily-date-heading"', self.javascript)
        self.assertNotIn('class="daily-paper-date"', self.javascript)

    def test_groups_and_sorts_by_normalized_publication_date(self):
        self.assertIn("paper.display_date||paper.publication_date", self.javascript)
        self.assertIn("ORDER BY normalized_publication_date(publication_date) DESC", self.api)

    def test_chinese_dates_and_titles_are_supported(self):
        self.assertIn("toLocaleDateString", self.javascript)
        self.assertIn("p.title_zh", self.javascript)

    def test_literature_panel_has_green_contrast(self):
        self.assertIn("var(--teal) 20%", self.css)

    def test_paper_cards_are_near_white_and_bordered(self):
        self.assertIn("background:color-mix(in srgb,#fff 94%,var(--panel))", self.css)
        self.assertIn("border:1px solid", self.css)


if __name__ == "__main__":
    unittest.main()

