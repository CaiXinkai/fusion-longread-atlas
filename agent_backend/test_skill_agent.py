from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import app
from skill_agent import SkillAgent
from skill_executor import ExecutionRecord, SkillExecutionError, SkillExecutionResult
from skill_llm import SkillPlan
from nl2sql import NL2SQLOutcome


class FakeRegistry:
    def names(self):
        return ["search-fusions"]


class FakeModel:
    def __init__(self, plan, answer="grounded answer"):
        self.returned_plan = plan
        self.returned_answer = answer
        self.plan_calls = 0
        self.answer_calls = 0
        self.last_output = None

    def plan(self, message, language, history):
        self.plan_calls += 1
        return self.returned_plan

    def answer(self, message, language, plan, output, history):
        self.answer_calls += 1
        self.last_output = output
        return self.returned_answer


class FakeExecutor:
    def __init__(self, output=None, error=None):
        self.output = output or {"meta": {}, "data": []}
        self.error = error
        self.calls = []

    def execute(self, skill, arguments, execution_id):
        self.calls.append((skill, arguments, execution_id))
        if self.error:
            raise self.error
        return SkillExecutionResult(
            record=ExecutionRecord(execution_id, skill, "a" * 64, "completed", 0, 1, 0, 10),
            output=self.output,
        )


class FakeNL2SQL:
    def handle(self, message, language, history=None):
        return NL2SQLOutcome(
            answer="NL2SQL grounded answer", status="completed",
            evidence={"query_id": "q1", "row_count": 1},
            rows=[{"gene_pair_id": "EML4|ALK", "fusion_name": "EML4--ALK"}],
        )


class SkillAgentLoopTests(unittest.TestCase):
    def test_one_turn_executes_exactly_one_skill_and_returns_citation(self):
        plan = SkillPlan("search-fusions", {"query": "ALK"}, "ollama")
        model = FakeModel(plan)
        executor = FakeExecutor({
            "meta": {"data_release": {"run_id": "r1"}},
            "data": [{"gene_pair_id": "EML4|ALK", "fusion_name": "EML4--ALK"}],
        })
        agent = SkillAgent(FakeRegistry(), executor, model)
        turn = agent.handle("查找ALK", "zh", [], request_id="req-1")
        self.assertEqual(turn.answer, "grounded answer")
        self.assertEqual(turn.tools_used, ["search-fusions"])
        self.assertEqual(len(executor.calls), 1)
        self.assertEqual(model.plan_calls, 1)
        self.assertEqual(model.answer_calls, 1)
        self.assertEqual(turn.citations[0]["label"], "EML4--ALK")
        self.assertIn("EML4%7CALK", turn.citations[0]["url"])

    def test_out_of_scope_does_not_execute_tools(self):
        model = FakeModel(SkillPlan(None, {}, "fallback"))
        executor = FakeExecutor()
        agent = SkillAgent(FakeRegistry(), executor, model)
        turn = agent.handle("今天天气？", "zh", request_id="req-2")
        self.assertFalse(executor.calls)
        self.assertEqual(model.answer_calls, 0)
        self.assertIn("不在", turn.answer)

    def test_unmatched_skill_question_falls_back_to_guardrailed_nl2sql(self):
        model = FakeModel(SkillPlan(None, {}, "fallback"))
        agent = SkillAgent(FakeRegistry(), FakeExecutor(), model, FakeNL2SQL())
        turn = agent.handle("按自定义条件统计融合", "zh", request_id="req-nl2sql")
        self.assertEqual(turn.skill, "nl2sql")
        self.assertEqual(turn.route_source, "nl2sql")
        self.assertEqual(turn.evidence["query_id"], "q1")
        self.assertEqual(turn.citations[0]["label"], "EML4--ALK")

    def test_empty_result_is_marked_before_answering(self):
        model = FakeModel(SkillPlan("search-fusions", {"query": "NONE"}, "ollama"))
        executor = FakeExecutor({"meta": {}, "data": []})
        agent = SkillAgent(FakeRegistry(), executor, model)
        agent.handle("查找NONE", "zh", request_id="req-3")
        self.assertTrue(model.last_output["meta"]["empty_result"])

    def test_execution_failure_returns_safe_message_without_model_answer(self):
        model = FakeModel(SkillPlan("search-fusions", {"query": "ALK"}, "ollama"))
        executor = FakeExecutor(error=SkillExecutionError("EXECUTION_TIMEOUT", "internal details"))
        agent = SkillAgent(FakeRegistry(), executor, model)
        turn = agent.handle("查找ALK", "zh", request_id="req-4")
        self.assertIn("安全终止", turn.answer)
        self.assertNotIn("internal details", turn.answer)
        self.assertEqual(model.answer_calls, 0)
        self.assertEqual(turn.evidence["execution_status"], "failed")
        self.assertEqual(turn.evidence["error_code"], "EXECUTION_TIMEOUT")

    def test_app_routes_skill_agent_mode_and_returns_trace_fields(self):
        fake_turn_agent = SkillAgent(
            FakeRegistry(),
            FakeExecutor({"meta": {}, "data": [{"gene_pair_id": "A|B", "fusion_name": "A--B"}]}),
            FakeModel(SkillPlan("search-fusions", {"query": "A--B"}, "fallback"), "answer"),
        )
        previous = os.environ.get("SKILL_AGENT_ENABLED")
        os.environ["SKILL_AGENT_ENABLED"] = "true"
        try:
            with patch("app.skill_agent_instance", return_value=fake_turn_agent):
                response = TestClient(app).post("/api/chat", json={"message": "A--B", "language": "zh"})
        finally:
            if previous is None:
                os.environ.pop("SKILL_AGENT_ENABLED", None)
            else:
                os.environ["SKILL_AGENT_ENABLED"] = previous
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["mode"], "skill_agent")
        self.assertEqual(payload["skill"], "search-fusions")
        self.assertTrue(payload["request_id"])
        self.assertEqual(payload["route_source"], "fallback")
        self.assertEqual(payload["evidence"]["execution_status"], "completed")


if __name__ == "__main__":
    unittest.main()
