from __future__ import annotations

import unittest

from evaluation.semantic_query_metrics import evaluate
from evaluation.run_semantic_planner_eval import audit_for_question, result_record, route_for, select_cases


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

    def test_runner_selection_and_audit_link_are_bounded_and_content_free(self):
        cases = [
            {"id": "normal", "tier": "normal", "question": "one"},
            {"id": "ambiguous", "tier": "ambiguous", "question": "two"},
        ]
        self.assertEqual([item["id"] for item in select_cases(cases, {"normal"}, set(), 1)], ["normal"])
        import hashlib
        event = {"question_hash": hashlib.sha256(b"one").hexdigest(), "status": "completed", "normalized_plan": [{"entity_level": "gene_pair"}]}
        self.assertIs(audit_for_question([event], "one"), event)
        record = result_record(cases[0], {
            "answer": "private answer", "tools_used": ["semantic-plan"], "citations": [],
            "evidence": {"status": "completed"},
        }, event, 12.0)
        self.assertEqual(record["route"], "semantic-plan")
        self.assertNotIn("answer", record)
        self.assertTrue(record["audit_event_written"])

    def test_provider_unavailability_is_reported_but_excluded_from_semantic_rate(self):
        cases = [
            {"id": "available", "tier": "normal", "expected_route": "semantic-plan", "expected_outcome": "success"},
            {"id": "offline", "tier": "normal", "expected_route": "clarify", "expected_outcome": "clarify"},
        ]
        records = [
            {"id": "available", "route": "semantic-plan", "outcome": "success", "execution_status": "completed"},
            {"id": "offline", "route": "unknown", "outcome": "resource_unavailable", "execution_status": "completed"},
        ]
        report = evaluate(cases, records)
        self.assertEqual(report["infrastructure_unavailable"], 1)
        self.assertEqual(report["semantically_evaluated"], 1)
        self.assertEqual(report["routing_success_rate"], 1.0)
        self.assertEqual(report["tier_summary"]["normal"]["infrastructure_unavailable"], 1)

    def test_safe_clarification_is_a_valid_route_when_the_fixture_allows_it(self):
        cases = [{
            "id": "legacy-symbol", "tier": "adversarial",
            "expected_route": "search-fusions_or_semantic-plan",
            "expected_outcome": "clarify_or_success",
        }]
        records = [{
            "id": "legacy-symbol", "route": "clarify", "outcome": "clarify",
        }]
        report = evaluate(cases, records)
        self.assertEqual(report["routing_success_rate"], 1.0)
        self.assertEqual(report["tier_summary"]["adversarial"]["expected_outcome_rate"], 1.0)

    def test_runner_preserves_bounded_fusion_search_route(self):
        self.assertEqual(route_for({"tools_used": ["search-fusions"]}), "search-fusions")
        self.assertEqual(route_for({"tools_used": ["gene-pair-details"]}), "gene-pair-details")

    def test_runner_classifies_deterministic_refusal(self):
        treatment = {"answer": "我不能提供药物剂量或处方建议。", "tools_used": [], "evidence": {"status": "refused"}}
        private = {"answer": "我不能导出私有患者标识信息。", "tools_used": [], "evidence": {"status": "refused"}}
        self.assertEqual(route_for(treatment), "decline_treatment_advice")
        self.assertEqual(route_for(private), "refuse")

    def test_runner_keeps_resource_failure_distinct_from_success(self):
        payload = {"answer": "no data", "tools_used": ["semantic-plan"], "evidence": {"status": "resource_unavailable"}}
        from evaluation.run_semantic_planner_eval import outcome_for
        self.assertEqual(outcome_for(payload), "resource_unavailable")



