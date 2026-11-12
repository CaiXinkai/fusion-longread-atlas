from __future__ import annotations

import unittest

from evaluation.semantic_query_metrics import evaluate


class SemanticQueryMetricsTests(unittest.TestCase):
    def test_scores_route_plan_sql_citations_and_reviewed_conclusions(self):
        cases = [{
            "id": "one", "expected_route": "semantic-aggregate", "requires_sql": True,
            "expected_plan": {"entity_level": "gene_pair"}, "expected_citation_ids": ["10.1/example"],
        }, {"id": "two", "expected_route": "clarify"}]
        records = [{
            "id": "one", "route": "semantic-aggregate", "execution_status": "completed", "sql_validated": True,
            "statistical_plan": {"entity_level": "gene_pair"}, "citations": [{"doi": "10.1/example"}],
            "unsupported_conclusion": False, "plan_validation_status": "completed", "audit_event_written": True,
        }, {"id": "two", "route": "clarify", "unsupported_conclusion": False}]
        report = evaluate(cases, records)
        self.assertEqual(report["routing_success_rate"], 1.0)
        self.assertEqual(report["sql_correctness_rate"], 1.0)
        self.assertEqual(report["semantic_scope_correctness_rate"], 1.0)
        self.assertEqual(report["plan_validation_success_rate"], 1.0)
        self.assertEqual(report["semantic_plan_audit_coverage"], 1.0)
        self.assertEqual(report["clarification_recall"], 1.0)
        self.assertEqual(report["citation_accuracy_recall"], 1.0)
        self.assertEqual(report["unsupported_conclusion_rate"], 0.0)

