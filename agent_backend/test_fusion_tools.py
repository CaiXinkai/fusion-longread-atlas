import unittest
from pathlib import Path

from fusion_tools import FusionTools, extract_fusion_term


DB = Path(__file__).resolve().parents[1] / "analysis/database/fusion_longread_core.sqlite"


@unittest.skipUnless(DB.is_file(), "local research database is not present")
class FusionToolsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tools = FusionTools(DB)

    def test_overview(self):
        result = self.tools.overview()
        self.assertGreater(result["isoform"], 0)
        self.assertGreater(result["gene_pair"], 0)

    def test_search_is_bounded(self):
        result = self.tools.search_fusions(limit=1000)
        self.assertLessEqual(len(result), 25)

    def test_search_and_detail(self):
        result = self.tools.search_fusions(limit=1)
        self.assertTrue(result)
        detail = self.tools.get_gene_pair(result[0]["gene_pair_id"])
        self.assertEqual(detail["gene_pair"]["gene_pair_id"], result[0]["gene_pair_id"])

    def test_isoform_detail(self):
        with self.tools._connect() as db:
            isoform_id = db.execute("SELECT isoform_id FROM isoform LIMIT 1").fetchone()[0]
        result = self.tools.get_isoform(isoform_id)
        self.assertEqual(result["isoform"]["isoform_id"], isoform_id)

    def test_extract_fusion_before_chinese_text(self):
        self.assertEqual(extract_fusion_term("EML4-ALK有什么证据？"), "EML4--ALK")


if __name__ == "__main__":
    unittest.main()

