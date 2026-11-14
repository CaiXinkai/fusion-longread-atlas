from __future__ import annotations

import json
import unittest
from pathlib import Path

from nl2sql.agent import NL2SQLAgent
from nl2sql.executor import NL2SQLExecutionError, ReadOnlySQLExecutor
from nl2sql.planner import NL2SQLPlanner
from nl2sql.validator import SQLValidationError, SQLValidator, ValidatedSQL
from skill_llm import OllamaUnavailable


DATABASE = Path(__file__).resolve().parents[1] / "analysis" / "database" / "fusion_longread_core.sqlite"


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def chat(self, messages, response_schema=None):
        self.calls.append((messages, response_schema))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class NL2SQLSecurityTests(unittest.TestCase):
    def setUp(self):
        self.validator = SQLValidator()

    @staticmethod
    def statistics_plan(filters=None, metrics=None):
        return json.dumps({
            "action": "query", "trusted_views": ["cancer_observations"],
            "entity_level": "gene_pair", "filters": filters or ["left_gene=EML4", "cohort=Cancer"],
            "group_by": [], "metrics": metrics or ["count_entities"],
            "denominator": "distinct normalized gene_pair_id in the Cancer cohort",
            "assumptions": ["direction preserved"], "message": "",
        })

    @staticmethod
    def sql_plan(sql, parameters, interpretation="direction-preserving left partner search"):
        return json.dumps({"sql": sql, "parameters": parameters, "interpretation": interpretation})

    @unittest.skipUnless(DATABASE.is_file(), "core SQLite fixture is not present in this checkout")
    def test_safe_parameterized_select_executes_read_only(self):
        query = self.validator.validate(
            "SELECT g.fusion_name,COUNT(DISTINCT c.sample_id) AS observations "
            "FROM gene_pair g JOIN gene_pair_sample_call c ON c.gene_pair_id=g.gene_pair_id "
            "WHERE g.left_gene=? GROUP BY g.gene_pair_id ORDER BY observations DESC",
            ["EML4"],
        )
        result = ReadOnlySQLExecutor(DATABASE, max_rows=10).execute(query)
        self.assertTrue(result.rows)
        self.assertEqual(result.rows[0]["fusion_name"], "EML4--ALK")
        self.assertIn("gene_pair", query.tables)

    def test_writes_multiple_statements_stars_and_private_columns_are_rejected(self):
        bad = (
            ("DELETE FROM sample", []),
            ("SELECT sample_id FROM sample; SELECT sample_id FROM sample", []),
            ("SELECT * FROM sample", []),
            ("SELECT input_fastq FROM sample", []),
            ("SELECT sequence FROM sequence_object", []),
            ("SELECT g.fusion_name FROM gene_pair g JOIN sample s", []),
            ("SELECT fusion_name FROM gene_pair WHERE left_gene = 'EML4'", []),
        )
        for sql, parameters in bad:
            with self.subTest(sql=sql), self.assertRaises(SQLValidationError):
                self.validator.validate(sql, parameters)

    def test_placeholder_mismatch_and_non_scalar_parameters_are_rejected(self):
        with self.assertRaises(SQLValidationError):
            self.validator.validate("SELECT fusion_name FROM gene_pair WHERE left_gene=?", [])
        with self.assertRaises(SQLValidationError):
            self.validator.validate("SELECT fusion_name FROM gene_pair WHERE left_gene=?", [["ALK"]])

    @unittest.skipUnless(DATABASE.is_file(), "core SQLite fixture is not present in this checkout")
    def test_sqlite_authorizer_is_a_second_defense(self):
        forged = ValidatedSQL(
            "SELECT input_fastq FROM sample", (), ("sample",), "forged"
        )
        with self.assertRaises(NL2SQLExecutionError):
            ReadOnlySQLExecutor(DATABASE).execute(forged)

    @unittest.skipUnless(DATABASE.is_file(), "core SQLite fixture is not present in this checkout")
    def test_executor_enforces_row_limit(self):
        query = self.validator.validate("SELECT gene_pair_id FROM gene_pair ORDER BY gene_pair_id", [])
        result = ReadOnlySQLExecutor(DATABASE, max_rows=3).execute(query)
        self.assertEqual(result.row_count, 3)
        self.assertTrue(result.truncated)

    def test_planner_validates_model_sql_before_returning(self):
        planner = NL2SQLPlanner(FakeClient([
            self.statistics_plan(),
            self.sql_plan("SELECT fusion_name FROM gene_pair WHERE left_gene=? ORDER BY fusion_name", ["EML4"], "EML4 as the left fusion partner"),
        ]))
        plan = planner.plan("EML4作为左侧基因时有哪些融合？", "zh")
        self.assertEqual(plan.action, "query")
        self.assertEqual(plan.query.parameters, ("EML4",))
        self.assertEqual(plan.statistical_plan["entity_level"], "gene_pair")

    def test_planner_repairs_quoted_cohort_into_parameter(self):
        invalid = self.sql_plan("SELECT fusion_name FROM gene_pair WHERE left_gene='EML4'", ["EML4"])
        repaired = self.sql_plan("SELECT fusion_name FROM gene_pair WHERE left_gene=?", ["EML4"])
        client = FakeClient([self.statistics_plan(), invalid, repaired])
        plan = NL2SQLPlanner(client).plan("癌症队列的平台", "zh")
        self.assertEqual(plan.query.parameters, ("EML4",))
        self.assertIn("String values must use placeholders", client.calls[2][0][-1]["content"])

    @unittest.skipUnless(DATABASE.is_file(), "core SQLite fixture is not present in this checkout")
    def test_end_to_end_nl2sql_returns_grounded_result(self):
        client = FakeClient([
            self.statistics_plan(),
            self.sql_plan("SELECT fusion_name FROM gene_pair WHERE left_gene=? ORDER BY fusion_name", ["EML4"]),
            "基于只读查询，发现若干 EML4 左侧融合。",
        ])
        agent = NL2SQLAgent(NL2SQLPlanner(client), ReadOnlySQLExecutor(DATABASE, max_rows=10), client)
        outcome = agent.handle("EML4作为左侧基因时有哪些融合？", "zh")
        self.assertEqual(outcome.status, "completed")
        self.assertEqual(outcome.tools_used, ["nl2sql"])
        self.assertTrue(outcome.rows)
        self.assertEqual(outcome.evidence["tables"], ["gene_pair"])
        self.assertEqual(outcome.evidence["statistical_plan"]["entity_level"], "gene_pair")
        self.assertNotIn("sql", outcome.evidence)

    @unittest.skipUnless(DATABASE.is_file(), "core SQLite fixture is not present in this checkout")
    def test_resource_failure_is_distinct_from_permission_denial(self):
        client = FakeClient([OllamaUnavailable("busy"), OllamaUnavailable("busy")])
        agent = NL2SQLAgent(NL2SQLPlanner(client), ReadOnlySQLExecutor(DATABASE), client)
        outcome = agent.handle("自定义统计", "zh")
        self.assertEqual(outcome.status, "resource_unavailable")
        self.assertEqual(outcome.evidence["error_code"], "MODEL_RESOURCE_UNAVAILABLE")
        self.assertEqual(outcome.answer, "后台语言模型的计算资源当前繁忙或不可用，请稍后重试。")

    @unittest.skipUnless(DATABASE.is_file(), "core SQLite fixture is not present in this checkout")
    def test_policy_failure_has_permission_specific_message(self):
        invalid = self.sql_plan("SELECT input_fastq FROM sample", [])
        client = FakeClient([self.statistics_plan(), invalid, invalid])
        agent = NL2SQLAgent(NL2SQLPlanner(client), ReadOnlySQLExecutor(DATABASE), client)
        outcome = agent.handle("读取原始文件路径", "zh")
        self.assertEqual(outcome.status, "permission_denied")
        self.assertEqual(outcome.evidence["error_code"], "SQL_POLICY_DENIED")
        self.assertIn("权限与安全策略", outcome.answer)


if __name__ == "__main__":
    unittest.main()

