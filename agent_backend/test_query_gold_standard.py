import sqlite3
import tempfile
import unittest
from pathlib import Path

from fusion_tools import FusionTools


class QueryGoldStandardTest(unittest.TestCase):
    """120 deterministic semantic cases over a controlled scientific fixture."""

    @classmethod
    def setUpClass(cls):
        cls.tempdir = tempfile.TemporaryDirectory()
        cls.database = Path(cls.tempdir.name) / "gold.sqlite"
        db = sqlite3.connect(cls.database)
        db.executescript("""
            CREATE TABLE gene_pair(gene_pair_id TEXT PRIMARY KEY,fusion_name TEXT,left_gene TEXT,right_gene TEXT);
            CREATE TABLE breakpoint(breakpoint_id TEXT PRIMARY KEY,gene_pair_id TEXT);
            CREATE TABLE isoform(isoform_id TEXT PRIMARY KEY,breakpoint_id TEXT,gene_pair_id TEXT);
            CREATE TABLE sample(sample_id TEXT PRIMARY KEY,cohort TEXT,cell_line TEXT,cancer TEXT);
            CREATE TABLE gene_pair_sample_call(run_id TEXT,sample_id TEXT,gene_pair_id TEXT,sample_support_reads INTEGER);
            CREATE TABLE isoform_normal_annotation(isoform_id TEXT,normal_detected INTEGER,normal_match_level TEXT);
        """)
        for index in range(30):
            pair = f"GENE{index:02d}|PARTNER{index:02d}"
            fusion = f"GENE{index:02d}--PARTNER{index:02d}"
            db.execute("INSERT INTO gene_pair VALUES (?,?,?,?)", (pair, fusion, f"GENE{index:02d}", f"PARTNER{index:02d}"))
            # Multiple structural rows deliberately exercise join-fanout safety.
            for branch in range((index % 3) + 1):
                breakpoint = f"BP{index:02d}_{branch}"
                isoform = f"ISO{index:02d}_{branch}"
                db.execute("INSERT INTO breakpoint VALUES (?,?)", (breakpoint, pair))
                db.execute("INSERT INTO isoform VALUES (?,?,?)", (isoform, breakpoint, pair))
                level = "GENE_PAIR_BREAKPOINT_CHAIN" if index % 3 == 0 else (
                    "GENE_PAIR_ONLY" if index % 3 == 1 else "NOT_DETECTED")
                db.execute("INSERT INTO isoform_normal_annotation VALUES (?,?,?)",
                           (isoform, int(index % 3 == 0), level))
            for sample_index in range((index % 5) + 1):
                sample = f"S{index:02d}_{sample_index}"
                db.execute("INSERT INTO sample VALUES (?,?,?,?)",
                           (sample, "Cancer", f"CL{index:02d}_{sample_index}", f"Cancer{index % 4}"))
                db.execute("INSERT INTO gene_pair_sample_call VALUES (?,?,?,?)",
                           ("RUN1", sample, pair, index + sample_index + 1))
        db.commit()
        db.close()
        cls.tools = FusionTools(cls.database)

    @classmethod
    def tearDownClass(cls):
        cls.tempdir.cleanup()

    def test_120_gold_cases(self):
        cases = []
        for index in range(30):
            expected = f"GENE{index:02d}|PARTNER{index:02d}"
            cases.extend([
                ({"query": f"GENE{index:02d}--PARTNER{index:02d}"}, expected),
                ({"query": f"PARTNER{index:02d}"}, expected),
                ({"query": f"GENE{index:02d}|PARTNER{index:02d}"}, expected),
                ({"query": f"GENE{index:02d}", "cancer": f"Cancer{index % 4}"}, expected),
            ])
        self.assertEqual(len(cases), 120)
        for arguments, expected in cases:
            with self.subTest(arguments=arguments):
                rows = self.tools.search_fusions(limit=25, **arguments)
                self.assertIn(expected, {row["gene_pair_id"] for row in rows})

    def test_support_is_not_multiplied_by_structure_joins(self):
        row = self.tools.search_fusions(query="GENE02|PARTNER02", limit=1)[0]
        expected = sum(2 + sample_index + 1 for sample_index in range(3))
        self.assertEqual(row["supporting_reads"], expected)
        self.assertEqual(row["breakpoint_count"], 3)
        self.assertEqual(row["isoform_count"], 3)

    def test_minimum_cell_lines_is_applied_before_limit(self):
        rows = self.tools.search_fusions(min_cell_lines=5, limit=25)
        self.assertTrue(rows)
        self.assertTrue(all(row["cancer_cell_line_count"] >= 5 for row in rows))

    def test_normal_evidence_vocabulary(self):
        exact = self.tools.search_fusions(query="GENE00|PARTNER00", limit=1)[0]
        related = self.tools.search_fusions(query="GENE01|PARTNER01", limit=1)[0]
        absent = self.tools.search_fusions(query="GENE02|PARTNER02", limit=1)[0]
        self.assertEqual(exact["normal_evidence_status"], "DETECTED_EXACT_ISOFORM")
        self.assertEqual(related["normal_evidence_status"], "RELATED_EVIDENCE_ONLY")
        self.assertEqual(absent["normal_evidence_status"], "NOT_DETECTED_IN_TESTED_NORMAL_DATA")


if __name__ == "__main__":
    unittest.main()
