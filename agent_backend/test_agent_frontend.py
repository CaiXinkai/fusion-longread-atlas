from __future__ import annotations

import unittest
from pathlib import Path


DOCS = Path(__file__).resolve().parents[1] / "docs"


class AgentFrontendContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (DOCS / "agent.html").read_text(encoding="utf-8")
        cls.javascript = (DOCS / "agent.js").read_text(encoding="utf-8")
        cls.css = (DOCS / "frontend-overrides.css").read_text(encoding="utf-8")

    def test_required_controls_exist_and_progress_is_created_in_message_stream(self):
        for element_id in (
            "agentClear", "agentDownload", "agentMessages", "agentForm", "agentInput", "agentSend", "agentProvider",
        ):
            self.assertIn(f'id="{element_id}"', self.html)
        self.assertIn("agent-thinking", self.javascript)
        self.assertIn("agent-inline-progress", self.javascript)
        self.assertIn("$('agentMessages').append(article)", self.javascript)

    def test_connected_status_hides_implementation_details(self):
        self.assertIn("图谱助手已连接", self.javascript)
        self.assertIn("Atlas assistant connected", self.javascript)
        self.assertNotIn("Skill Agent 已就绪", self.javascript)
        self.assertNotIn("Qwen + Skills + read-only API", self.javascript)

    def test_frontend_does_not_contain_internal_credentials(self):
        combined = self.html + self.javascript
        for forbidden in ("DATA_API_TOKEN", "X-Internal-Token", "fusion_longread_core.sqlite", "FUSION_POSTGRES_DSN"):
            self.assertNotIn(forbidden, combined)

    def test_messages_use_dom_text_not_inner_html(self):
        self.assertNotIn("innerHTML", self.javascript)
        self.assertIn("textContent", self.javascript)
        self.assertIn("safeHref", self.javascript)
        self.assertIn("model_provider:$('agentProvider').value", self.javascript)
        self.assertNotIn("DEEPSEEK_API_KEY", self.html + self.javascript)

    def test_safe_markdown_supports_bold_headings_and_lists(self):
        self.assertIn("renderSafeMarkdown", self.javascript)
        self.assertIn("appendInlineMarkdown", self.javascript)
        self.assertIn("document.createElement('strong')", self.javascript)
        self.assertIn("document.createElement('ul')", self.javascript)
        self.assertIn("文献主要发现", self.javascript)
        self.assertIn("Atlas\\s*观察", self.javascript)
        self.assertIn("model_provider:$('agentProvider').value", self.javascript)
        self.assertNotIn("DEEPSEEK_API_KEY", self.html + self.javascript)
        self.assertIn("可以进行查询和分析PC-FRIA数据", self.javascript)

    def test_safe_markdown_supports_tables_and_section_dividers(self):
        self.assertIn("agent-table-wrap", self.javascript)
        self.assertIn("isPipeLine", self.javascript)
        self.assertIn("previous>=0&&next<all.length", self.javascript)
        self.assertIn("document.createElement('table')", self.javascript)
        self.assertIn("document.createElement('th')", self.javascript)
        self.assertIn("agent-section-divider", self.javascript)
        self.assertIn(".agent-message-text .agent-table-wrap th", self.css)
        self.assertIn("font-weight:800", self.css)
        self.assertIn("20261106-agent-tables-v2", self.html)
        self.assertIn("min-height:650px", self.css)
        self.assertIn("background:#fff", self.css)

    def test_bilingual_progress_and_evidence_labels_exist(self):
        for label in (
            "Selecting a reviewed Skill", "正在选择已审核的 Skill",
            "Data release", "数据版本", "reconstructed FFPM", "重建 FFPM",
        ):
            self.assertIn(label, self.javascript)

    def test_download_and_clear_are_local_browser_actions(self):
        self.assertIn("downloadConversation", self.javascript)
        self.assertIn("clearConversation", self.javascript)
        self.assertIn("URL.createObjectURL", self.javascript)
        self.assertIn("JSON.stringify", self.javascript)

    def test_mobile_styles_cover_progress_and_evidence(self):
        self.assertIn("@media(max-width:600px)", self.css)
        self.assertIn(".agent-inline-progress", self.css)
        self.assertIn(".agent-evidence-meta", self.css)


if __name__ == "__main__":
    unittest.main()

