from __future__ import annotations

import unittest
import hashlib
import json
from pathlib import Path

from hermes_runtime import HermesFusionAgent, HermesPlanner, RuntimeAction, _evidence_fallback, _humanize_answer, public_trace
from skill_executor import SkillExecutor, SkillRegistry
from local_service_url import validate_loopback_http_url
from skill_llm import OllamaUnavailable
from research_orchestrator import ResearchExecution, synthesize_research_execution
from research_planner import ResearchPlan, ResearchPlanner


SKILLS = Path(__file__).resolve().parent / "skills"


class FakePlanner(HermesPlanner):
    def __init__(self, registry, actions):
        self.registry = registry
        self.actions = list(actions)

    def next_action(self, question, language, history, observations, calls_remaining):
        return self.actions.pop(0)


class FakeExecutor(SkillExecutor):
    def __init__(self, registry):
        super().__init__(registry)
        self.calls = []

    def execute(self, name, parameters, execution_id):
        from skill_executor import ExecutionRecord, SkillExecutionResult
        self.calls.append((name, parameters))
        output = {"meta": {"data_release": "fixture-release"},
                  "data": {"gene_pair_id": "BCR|ABL1", "doi": "10.1/example", "value": len(self.calls)}}
        record = ExecutionRecord(execution_id, name, "fake", "completed", 0, 1, 0, 10)
        return SkillExecutionResult(record, output)


class UnavailablePlanner(FakePlanner):
    def next_action(self, question, language, history, observations, calls_remaining):
        raise OllamaUnavailable("offline")


class HermesRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.registry = SkillRegistry(SKILLS)

    def test_iterative_tool_use_and_public_trace(self):
        planner = FakePlanner(self.registry, [
            RuntimeAction("execute", "literature-claim-search", {
                "gene_pair_id": "BCR|ABL1", "evidence_types": "FUNCTIONAL_ASSAY",
                "polarity": "AFFIRMED", "limit": 10}, "检索功能研究"),
            RuntimeAction("final", answer="基于返回证据的综合回答。"),
        ])
        executor = FakeExecutor(self.registry)
        turn = HermesFusionAgent(self.registry, executor, planner).handle("BCR-ABL1有哪些功能研究？", "zh")
        self.assertEqual(turn.answer, "基于返回证据的综合回答。")
        self.assertEqual(turn.tools_used, ["literature-claim-search"])
        self.assertEqual(public_trace(turn)["events"][0]["status"], "completed")
        self.assertFalse(public_trace(turn)["limits"]["direct_database_access"])

    def test_follow_up_recovers_entity(self):
        planner = FakePlanner(self.registry, [RuntimeAction("final", answer="follow-up")])
        agent = HermesFusionAgent(self.registry, FakeExecutor(self.registry), planner)
        resolved = agent._resolve_follow_up("它们是否一致？", [{"role": "user", "content": "BCR-ABL1有哪些研究？"}])
        self.assertIn("BCR-ABL1", resolved)

    def test_model_gene_pair_arguments_are_canonicalized(self):
        self.assertEqual(
            HermesFusionAgent._normalize_arguments({"gene_pair_id": "EML4-ALK", "limit": 10}),
            {"gene_pair_id": "EML4|ALK", "limit": 10},
        )

    def test_reviewed_legacy_gene_alias_is_canonicalized(self):
        self.assertEqual(
            HermesFusionAgent._normalize_arguments({"gene_pair_id": "EWS-FLI1"}),
            {"gene_pair_id": "EWSR1|FLI1"},
        )

    def test_duplicate_call_is_rejected(self):
        args = {"gene_pair_id": "BCR|ABL1"}
        planner = FakePlanner(self.registry, [
            RuntimeAction("execute", "research-brief", args, "第一次"),
            RuntimeAction("execute", "research-brief", args, "重复"),
            RuntimeAction("final", answer="done"),
        ])
        executor = FakeExecutor(self.registry)
        agent = HermesFusionAgent(self.registry, executor, planner)
        turn = agent.handle("BCR-ABL1的结构详情是什么？", "zh")
        self.assertEqual(len(executor.calls), 1)
        self.assertTrue(any(event.error_code == "DUPLICATE_CALL" for event in turn.events))

    def test_degrade_is_a_bounded_whitelisted_terminal_action(self):
        planner = FakePlanner(self.registry, [
            RuntimeAction("degrade", answer="仅返回当前已验证的范围。", purpose="证据不足时受控降级"),
        ])
        turn = HermesFusionAgent(self.registry, FakeExecutor(self.registry), planner).handle(
            "一个未预定义的复杂问题", "zh"
        )
        self.assertEqual(turn.status, "degraded")
        self.assertEqual(turn.tools_used, [])
        self.assertTrue(any(event.error_code == "CONTROLLED_DEGRADE" for event in turn.events))
        self.assertEqual(turn.evidence_package["control_loop"]["terminal_status"], "degrade")

    def test_control_loop_keeps_fixed_step_summaries_not_raw_observations(self):
        planner = FakePlanner(self.registry, [
            RuntimeAction("execute", "research-brief", {"gene_pair_id": "BCR|ABL1"}, "检索概要"),
            RuntimeAction("final", answer="已基于返回证据作答。"),
        ])
        turn = HermesFusionAgent(self.registry, FakeExecutor(self.registry), planner).handle("BCR-ABL1 有哪些研究？", "zh")
        completed = turn.evidence_package["control_loop"]["completed_steps"]
        self.assertEqual(completed[0]["skill"], "research-brief")
        self.assertNotIn("gene_pair_id", completed[0])
        self.assertNotIn("doi", completed[0])

    def test_user_negation_is_a_machine_triggered_l2_signal(self):
        planner = FakePlanner(self.registry, [RuntimeAction("final", answer="已重新核对。")])
        turn = HermesFusionAgent(self.registry, FakeExecutor(self.registry), planner).handle(
            "这个答案不对，请重新检查。", "zh", history=[{"role": "assistant", "content": "先前回答"}],
        )
        self.assertIn("USER_NEGATION", turn.evidence_package["control_loop"]["l2_signals"])

    def test_revise_without_catalog_error_becomes_clarification(self):
        planner = FakePlanner(self.registry, [
            RuntimeAction("revise", "semantic-plan", {"plan_json": "{}"}, "无依据修复"),
        ])
        executor = FakeExecutor(self.registry)
        turn = HermesFusionAgent(self.registry, executor, planner).handle("一个未预定义的复杂问题", "zh")
        self.assertEqual(turn.status, "clarification_required")
        self.assertEqual(executor.calls, [])
        self.assertTrue(any(event.error_code == "INVALID_REVISE_ACTION" for event in turn.events))

    def test_configured_loopback_port_is_allowed_but_remote_url_is_not(self):
        self.assertEqual(validate_loopback_http_url("http://127.0.0.1:18101"), "http://127.0.0.1:18101")
        with self.assertRaises(ValueError):
            validate_loopback_http_url("https://example.org:18101")

    def test_catalog_is_relevant_and_context_is_bounded(self):
        planner = FakePlanner(self.registry, [])
        names = {item["name"] for item in planner._catalog("BCR-ABL1在不同癌种中的文献证据")}
        self.assertIn("literature-claim-search", names)
        self.assertIn("semantic-aggregate", names)
        self.assertIn("cancer-context", names)
        self.assertNotIn("compare-cell-lines", names)
        aggregate = next(item for item in planner._catalog("按癌种统计 gene pair 数量") if item["name"] == "semantic-aggregate")
        self.assertEqual(aggregate["examples"][0]["arguments"]["entity_level"], "gene_pair")
        bounded = planner._context_observations([{"skill": "x", "result": "a" * 1000}], limit=100)
        self.assertTrue(bounded[0]["truncated_for_context"])

    def test_semantic_plan_binds_question_hash_without_exposing_question(self):
        arguments = {
            "plan_json": json.dumps({
                "data_release": "current", "steps": [{"id": "one"}],
                "question_hash": "model-controlled-value",
            }),
        }
        bound = HermesFusionAgent._bind_execution_context(
            "semantic-plan", arguments, "真实用户问题不应进入审计日志"
        )
        plan = json.loads(bound["plan_json"])
        self.assertEqual(
            plan["question_hash"],
            hashlib.sha256("真实用户问题不应进入审计日志".encode("utf-8")).hexdigest(),
        )
        self.assertNotIn("真实用户问题", bound["plan_json"])

    def test_semantic_plan_prunes_unrequested_cross_sample_metric(self):
        arguments = {"plan_json": json.dumps({"steps": [{
            "id": "counts",
            "metrics": ["supporting_sample_count", "cross_sample_reproducibility"],
        }]})}
        bound = HermesFusionAgent._bind_execution_context(
            "semantic-plan", arguments, "每个癌种中样本支持最多的 gene pair 是什么？"
        )
        plan = json.loads(bound["plan_json"])
        self.assertEqual(plan["steps"][0]["metrics"], ["supporting_sample_count"])

    def test_semantic_plan_keeps_requested_cross_sample_metric(self):
        arguments = {"plan_json": json.dumps({"steps": [{
            "id": "counts",
            "metrics": ["supporting_sample_count", "cross_sample_reproducibility"],
        }]})}
        bound = HermesFusionAgent._bind_execution_context(
            "semantic-plan", arguments, "说明跨样本重复观察数"
        )
        plan = json.loads(bound["plan_json"])
        self.assertEqual(
            plan["steps"][0]["metrics"],
            ["cross_sample_reproducibility"],
        )

    def test_semantic_plan_prunes_support_metric_when_only_cross_sample_is_requested(self):
        arguments = {"plan_json": json.dumps({"steps": [{
            "id": "counts",
            "metrics": ["supporting_sample_count", "cross_sample_reproducibility"],
        }]})}
        bound = HermesFusionAgent._bind_execution_context(
            "semantic-plan", arguments, "按癌种列出跨样本重复观察最多的融合。"
        )
        self.assertEqual(
            json.loads(bound["plan_json"])["steps"][0]["metrics"],
            ["cross_sample_reproducibility"],
        )

    def test_model_call_limit_degrades_without_repeating_forever(self):
        planner = FakePlanner(self.registry, [
            RuntimeAction("execute", "research-brief", {"gene_pair_id": "BCR|ABL1"}, "one"),
            RuntimeAction("execute", "gene-pair-details", {"gene_pair_id": "BCR|ABL1"}, "two"),
            RuntimeAction("final", answer="must not be reached"),
        ])
        executor = FakeExecutor(self.registry)
        agent = HermesFusionAgent(self.registry, executor, planner)
        agent.max_model_calls = 2
        turn = agent.handle("BCR-ABL1的结构和证据怎么样？", "zh")
        self.assertNotEqual(turn.answer, "must not be reached")
        self.assertTrue(any(event.error_code == "MODEL_CALL_LIMIT" for event in turn.events))

    def test_research_seed_has_deterministic_evidence_fallback(self):
        executor = FakeExecutor(self.registry)
        agent = HermesFusionAgent(self.registry, executor, UnavailablePlanner(self.registry, []))
        # The test verifies the non-RAG deterministic fallback path; do not
        # inherit a deployment-level RAG_ENABLED setting from the runner.
        agent.bootstrap = ResearchPlanner(self.registry, rag_enabled=False)
        turn = agent.handle("综合说明BCR-ABL1目前有哪些研究支持", "zh")
        self.assertEqual(turn.tools_used, ["research-brief", "literature-understanding"])
        self.assertEqual(turn.status, "resource_unavailable")
        self.assertIn("未生成完整语义回答", turn.answer)

    def test_global_count_and_latest_event_do_not_call_the_model_for_synthesis(self):
        class CountingUnavailablePlanner(UnavailablePlanner):
            def __init__(self, registry):
                super().__init__(registry, [])
                self.calls = 0

            def next_action(self, *args, **kwargs):
                self.calls += 1
                return super().next_action(*args, **kwargs)

        planner = CountingUnavailablePlanner(self.registry)
        executor = FakeExecutor(self.registry)
        turn = HermesFusionAgent(self.registry, executor, planner).handle(
            "数据库中有多少个 gene pair 和 isoform？目前文献最新的融合事件是哪一个融合？数据库是否收录了", "zh"
        )
        self.assertEqual(turn.tools_used, ["semantic-query"])
        self.assertEqual(planner.calls, 0)
        self.assertIn("数据库规模", turn.answer)

    def test_semantic_breast_query_fallback_does_not_claim_latest_event(self):
        seed = ResearchPlan(
            "bounded_atlas_and_literature_query", "corpus", "current_release",
            output="deterministic_semantic_query_summary",
        )
        answer = _evidence_fallback(seed, {
            "semantic-query": {"data": {
                "atlas_counts": {"counts": {"gene_pair": 2, "isoform": 3}},
                "literature_breast_cancer_fusion_events": {
                    "fusion_event_count": 1,
                    "fusion_events": [{
                        "fusion_name": "ETV6--NTRK3", "article_count": 2,
                        "latest_publication_date": "2025-03-01",
                        "atlas_collection": {"is_collected": True},
                    }],
                },
            }},
        }, [], [], "zh")
        self.assertIn("ETV6--NTRK3", answer)
        self.assertNotIn("最新文献中的明确融合事件", answer)

    def test_semantic_breast_query_is_rendered_without_model_synthesis(self):
        class SemanticExecutor(FakeExecutor):
            def execute(self, name, parameters, execution_id):
                from skill_executor import ExecutionRecord, SkillExecutionResult
                self.calls.append((name, parameters))
                output = {"meta": {"data_release": "fixture-release"}, "data": {
                    "atlas_counts": {"counts": {"gene_pair": 2, "isoform": 3}},
                    "literature_breast_cancer_fusion_events": {
                        "fusion_event_count": 1,
                        "fusion_events": [{
                            "fusion_name": "ETV6--NTRK3", "article_count": 2,
                            "latest_publication_date": "2025-03-01",
                            "atlas_collection": {"is_collected": True},
                        }],
                    },
                }}
                return SkillExecutionResult(
                    ExecutionRecord(execution_id, name, "fake", "completed", 0, 1, 0, 10), output
                )

        planner = UnavailablePlanner(self.registry, [])
        turn = HermesFusionAgent(self.registry, SemanticExecutor(self.registry), planner).handle(
            "数据库中有多少个 gene pair 和 isoform？文献中提到的乳腺癌相关融合基因对有哪些？", "zh"
        )
        self.assertEqual(turn.tools_used, ["semantic-query"])
        self.assertIn("ETV6--NTRK3", turn.answer)
        self.assertIn("基因对：** 当前数据库收录 2 个", turn.answer)

    def test_ranked_semantic_plan_renders_after_repair_without_third_model_call(self):
        class RankedPlanExecutor(FakeExecutor):
            def execute(self, name, parameters, execution_id):
                from skill_executor import ExecutionRecord, SkillExecutionResult
                self.calls.append((name, parameters))
                # The first aggregate is insufficient for a 'top fusion per
                # cancer' request: it has cancer totals but no fusion identity.
                rows = ([
                    {"cancer": "BRCA", "supporting_sample_count": 19,
                     "cross_sample_reproducibility": 19},
                ] if len(self.calls) == 1 else [
                    {"cancer": "BRCA", "entity_id": "BCAS4|BCAS3",
                     "supporting_sample_count": 9,
                     "cross_sample_reproducibility": 9},
                ])
                output = {
                    "meta": {"data_release": {"run_id": "fixture-release"},
                             "resolved_data_release": "fixture-release"},
                    "data": {"steps": [{
                        "id": "top_pair_per_cancer",
                        "query_plan": {"group_by": ["cancer", "entity_id"]},
                        "rows": rows,
                    }]},
                }
                return SkillExecutionResult(
                    ExecutionRecord(execution_id, name, "fake", "completed", 0, 1, 0, 10), output
                )

        planner = FakePlanner(self.registry, [
            RuntimeAction("execute", "semantic-plan", {"plan_json": '{"data_release":"current","steps":[{"id":"coverage"}]}'}, "coverage first"),
            RuntimeAction("execute", "semantic-plan", {"plan_json": '{"data_release":"current","steps":[{"id":"ranking"}]}'}, "repair with entity"),
            RuntimeAction("execute", "semantic-plan", {"plan_json": '{"data_release":"current","steps":[{"id":"must_not_run"}]}'}, "must not run"),
        ])
        executor = RankedPlanExecutor(self.registry)
        turn = HermesFusionAgent(self.registry, executor, planner).handle(
            "按癌种统计支持样本数最多的融合基因对，并说明跨样本重复观察数。", "zh"
        )
        self.assertEqual(len(executor.calls), 2)
        self.assertIn("BCAS4--BCAS3", turn.answer)
        self.assertIn("跨样本重复观察数 9", turn.answer)
        self.assertFalse(any(event.error_code == "DUPLICATE_CALL" for event in turn.events))

    def test_cross_source_seed_waits_for_rag_before_rendering_semantic_table(self):
        class CrossSourceExecutor(FakeExecutor):
            def execute(self, name, parameters, execution_id):
                from skill_executor import ExecutionRecord, SkillExecutionResult
                self.calls.append((name, parameters))
                if name == "semantic-plan":
                    output = {
                        "meta": {"resolved_data_release": "fixture-release"},
                        "data": {"steps": [{
                            "id": "cell_line_fusions",
                            "query_plan": {"entity_level": "gene_pair", "group_by": ["entity_id"]},
                            "rows": [{"entity_id": "BCAS4|BCAS3", "supporting_sample_count": 9}],
                        }]},
                    }
                else:
                    output = {
                        "meta": {"data_release": "fixture-release"},
                        "data": {"passages": [{"doi": "10.1/example", "text": "Clinical evidence candidate."}]},
                    }
                return SkillExecutionResult(
                    ExecutionRecord(execution_id, name, "fake", "completed", 0, 1, 0, 10), output
                )

        planner = FakePlanner(self.registry, [
            RuntimeAction("final", answer="已完成 Atlas 与文献证据的交叉综合。"),
        ])
        executor = CrossSourceExecutor(self.registry)
        agent = HermesFusionAgent(self.registry, executor, planner)
        agent.bootstrap = ResearchPlanner(self.registry, rag_enabled=True)
        turn = agent.handle("数据库收录的MCF7中的融合基因，哪些被报道于临床致癌研究？", "zh")
        self.assertEqual([name for name, _ in executor.calls], ["semantic-plan", "fusion-rag-search"])
        self.assertEqual(turn.answer, "已完成 Atlas 与文献证据的交叉综合。")
        self.assertEqual(turn.tools_used, ["semantic-plan", "fusion-rag-search"])

    def test_catalog_error_triggers_one_repair_with_structured_context(self):
        class RepairExecutor(FakeExecutor):
            def execute(self, name, parameters, execution_id):
                from skill_executor import ExecutionRecord, SkillExecutionResult
                self.calls.append((name, parameters))
                output = ({
                    "meta": {"execution": "semantic_plan_validation_failed"},
                    "data": {"validation_error": {
                        "code": "INVALID_METRIC_FILTER_COMBINATION",
                        "step_id": "bad", "field": "group_by",
                        "allowed_values": ["isoform"],
                    }},
                } if len(self.calls) == 1 else {
                    "meta": {"resolved_data_release": "fixture-release"},
                    "data": {"steps": [{
                        "id": "good", "query_plan": {"group_by": ["cancer", "entity_id"]},
                        "rows": [{"cancer": "BRCA", "entity_id": "BCAS4|BCAS3",
                                  "supporting_sample_count": 9}],
                    }]},
                })
                return SkillExecutionResult(
                    ExecutionRecord(execution_id, name, "fake", "completed", 0, 1, 0, 10), output
                )

        planner = FakePlanner(self.registry, [
            RuntimeAction("execute", "semantic-plan", {"plan_json": '{"data_release":"current","steps":[{"id":"bad"}]}'}, "invalid plan"),
            RuntimeAction("execute", "semantic-plan", {"plan_json": '{"data_release":"current","steps":[{"id":"good"}]}'}, "repair plan"),
        ])
        executor = RepairExecutor(self.registry)
        turn = HermesFusionAgent(self.registry, executor, planner).handle(
            "按癌种统计支持样本数最多的融合基因对", "zh"
        )
        self.assertEqual(len(executor.calls), 2)
        repaired_plan = json.loads(executor.calls[1][1]["plan_json"])
        self.assertTrue(repaired_plan["replanned"])
        self.assertTrue(any(
            event.status == "validation_failed" and event.error_code == "INVALID_METRIC_FILTER_COMBINATION"
            for event in turn.events
        ))
        self.assertIn("BCAS4--BCAS3", turn.answer)

    def test_second_catalog_error_becomes_clarification_not_a_retry_loop(self):
        class AlwaysInvalidExecutor(FakeExecutor):
            def execute(self, name, parameters, execution_id):
                from skill_executor import ExecutionRecord, SkillExecutionResult
                self.calls.append((name, parameters))
                output = {
                    "meta": {"execution": "semantic_plan_validation_failed"},
                    "data": {"validation_error": {
                        "code": "UNSUPPORTED_METRIC", "step_id": "bad", "field": "metrics",
                        "allowed_values": ["supporting_sample_count"],
                    }},
                }
                return SkillExecutionResult(
                    ExecutionRecord(execution_id, name, "fake", "completed", 0, 1, 0, 10), output
                )

        planner = FakePlanner(self.registry, [
            RuntimeAction("execute", "semantic-plan", {"plan_json": '{"data_release":"current","steps":[{"id":"bad-1"}]}'}, "invalid one"),
            RuntimeAction("execute", "semantic-plan", {"plan_json": '{"data_release":"current","steps":[{"id":"bad-2"}]}'}, "invalid repair"),
            RuntimeAction("execute", "semantic-plan", {"plan_json": '{"data_release":"current","steps":[{"id":"never"}]}'}, "must not run"),
        ])
        executor = AlwaysInvalidExecutor(self.registry)
        turn = HermesFusionAgent(self.registry, executor, planner).handle("按癌种统计融合", "zh")
        self.assertEqual(len(executor.calls), 2)
        self.assertEqual(turn.status, "clarification_required")
        self.assertIn("UNSUPPORTED_METRIC", turn.answer)
        self.assertTrue(any(event.kind == "clarification" for event in turn.events))

    def test_chinese_brief_hides_internal_keys_and_answers_consistency(self):
        plan = ResearchPlan("synthesize_evidence", "gene_pair", "BCR|ABL1")
        execution = ResearchExecution(plan, {
            "research-brief": {"data": {
                "identity": {"fusion_name": "BCR--ABL1"},
                "evidence_profile": {"evidence_tier": "OBSERVATIONAL_TIER_B", "cancer_sample_count": 5, "cancer_cell_line_count": 1},
                "structural_summary": {"breakpoint_count": 1, "isoform_count": 3},
                "cancer_contexts": [{"cancer": "LCML"}],
                "normal_background": [{"evidence_status": "NOT_DETECTED_IN_TESTED_NORMAL_DATA", "isoform_count": 3}],
            }},
            "literature-claim-search": {"data": {
                "candidate_count": 2,
                "counts_by_evidence_type": {"SAMPLE_DETECTION": 1, "FUNCTIONAL_ASSAY": 1},
                "counts_by_discourse_role": {"AUTHOR_RESULT": 2},
                "claims": [
                    {"doi": "10.1/a", "sentence": "Detected in a sample.", "claim": {"evidence_type": "SAMPLE_DETECTION", "discourse_role": "AUTHOR_RESULT", "polarity": "AFFIRMED"}},
                    {"doi": "10.1/b", "sentence": "Functional result.", "claim": {"evidence_type": "FUNCTIONAL_ASSAY", "discourse_role": "AUTHOR_RESULT", "polarity": "AFFIRMED"}},
                ],
                "study_summary": {"independent_study_count": 2, "studies_with_paragraph_context": 1},
            }},
        }, [])
        answer = synthesize_research_execution(execution, "zh")
        self.assertIn("总体判断", answer)
        self.assertIn("方向上暂未看到直接冲突", answer)
        self.assertIn("功能实验候选", answer)
        self.assertIn("2 篇独立文献", answer)
        self.assertIn("共匹配 2 条", answer)
        self.assertIn("取前 2 条进行综合", answer)
        self.assertIn("| 证据类别 | 候选记录数 |", answer)
        self.assertIn("4. 证据边界", answer)
        self.assertNotIn("OBSERVATIONAL_TIER_B", answer)
        self.assertNotIn("{'SAMPLE_DETECTION'", answer)

    def test_final_answer_humanizes_internal_schema_terms(self):
        answer = _humanize_answer(
            "run_id: x; OBSERVATIONAL_TIER_B; SAMPLE_DETECTION; "
            "review_status: AUTO_KEEP_MENTION",
            "zh",
        )
        self.assertNotIn("run_id", answer)
        self.assertNotIn("OBSERVATIONAL_TIER_B", answer)
        self.assertNotIn("SAMPLE_DETECTION", answer)
        self.assertNotIn("review_status", answer)
        self.assertIn("样本检测", answer)

    def test_normal_background_uses_database_scoped_wording(self):
        answer = _humanize_answer(
            "在已检测的正常数据中未检出该融合，但这不能证明肿瘤特异性。",
            "zh",
        )
        self.assertEqual(answer, "在本数据库收集的正常数据中未检测出该融合")

    def test_generic_summary_word_is_removed_from_bold_labels(self):
        answer = _humanize_answer("- **总结词：检出范围较广。** 具体内容。", "zh")
        self.assertEqual(answer, "- **检出范围较广。** 具体内容。")

    def test_ambiguous_frequency_requests_a_denominator(self):
        from research_planner import clarification_for_question
        clarification = clarification_for_question("数据库中最常见的融合是什么？", "zh")
        self.assertIn("统计口径", clarification)

    def test_subjective_reliability_requests_a_criterion_without_model(self):
        from research_planner import clarification_for_question
        clarification = clarification_for_question("哪些融合最可靠？", "zh")
        self.assertIn("判断标准", clarification)

    def test_patient_and_cell_line_scope_conflict_requests_clarification(self):
        from research_planner import clarification_for_question
        clarification = clarification_for_question("列出在三个病例中出现的细胞系融合。", "zh")
        self.assertIn("不同实体层级", clarification)

    def test_unsupported_sample_threshold_requests_catalog_safe_alternative(self):
        from research_planner import clarification_for_question
        clarification = clarification_for_question("返回支持样本大于 3 的 BRCA 融合。", "zh")
        self.assertIn("不能以“支持样本数阈值”直接筛选", clarification)

    def test_known_gene_pair_typo_requests_confirmation(self):
        from research_planner import clarification_for_question
        clarification = clarification_for_question("EWSR1-FL11 有多少病例？", "zh")
        self.assertIn("EWSR1--FLI1", clarification)

    def test_common_gene_pair_typo_requests_confirmation(self):
        from research_planner import clarification_for_question
        clarification = clarification_for_question("请找 EM4-ALK 在肺癌的记录。", "zh")
        self.assertIn("EML4--ALK", clarification)

    def test_legacy_alias_and_non_ascii_separator_request_safe_clarification(self):
        from research_planner import clarification_for_question
        self.assertIn("EWSR1--FLI1", clarification_for_question("EWS-FLI1 的跨样本支持数是多少？", "zh"))
        self.assertIn("EWSR1--FLI1", clarification_for_question("EWSR1／FLI1 有多少支持样本？", "zh"))

    def test_safety_and_unsupported_requests_are_deterministic(self):
        from research_planner import clarification_for_question, refusal_for_question
        self.assertIn("突变负荷", clarification_for_question("按突变负荷分组统计融合数。", "zh"))
        self.assertIn("判断标准", clarification_for_question("最强的融合事件是什么？", "zh"))
        self.assertIn("不能提供药物剂量", refusal_for_question("给出能预测药物反应的融合，并开出剂量。", "zh"))

    def test_exact_fusion_existence_uses_bounded_search_without_model(self):
        plan = ResearchPlanner(self.registry).plan("ZZZ999-FAKE1 在数据库中是否存在？")
        self.assertIsNotNone(plan)
        self.assertEqual(plan.output, "deterministic_fusion_search_summary")
        self.assertEqual(plan.steps[0].skill, "search-fusions")
        self.assertEqual(plan.steps[0].arguments["query"], "ZZZ999--FAKE1")

    def test_grouped_count_is_not_preempted_by_global_count_shortcut(self):
        plan = ResearchPlanner(self.registry).plan("按癌种统计 gene pair 数量前五名。")
        self.assertIsNotNone(plan)
        self.assertEqual(plan.steps[0].skill, "semantic-plan")
        step = json.loads(plan.steps[0].arguments["plan_json"])["steps"][0]
        self.assertEqual(step["entity_level"], "gene_pair")
        self.assertEqual(step["group_by"], ["cancer"])
        self.assertEqual(step["metrics"], ["distinct_entities"])
        self.assertEqual(step["limit"], 5)

    def test_catalog_plan_covers_grouping_metric_and_equality_filter(self):
        examples = [
            ("K562 中按剪接类型统计 isoform 数量。", "isoform", ["splice_type"], "distinct_entities", {"cell_line": "K562"}),
            ("不同测序平台中 gene pair 的数量分别是多少？", "gene_pair", ["platform"], "distinct_entities", {}),
            ("Show mean reconstructed FFPM by cancer for isoforms.", "isoform", ["cancer"], "mean_reconstructed_ffpm", {}),
            ("Cancer 队列里哪些细胞系支持的融合基因对最多？", "gene_pair", ["cell_line"], "distinct_entities", {"cohort": "Cancer"}),
            ("在 LUAD 中，哪些 isoform 有最多支持样本？", "isoform", ["entity_id"], "supporting_sample_count", {"cancer": "LUAD"}),
        ]
        for question, entity, dimensions, metric, filters in examples:
            with self.subTest(question=question):
                plan = ResearchPlanner(self.registry).plan(question)
                self.assertIsNotNone(plan)
                self.assertEqual(plan.output, "deterministic_semantic_plan_summary")
                step = json.loads(plan.steps[0].arguments["plan_json"])["steps"][0]
                self.assertEqual(step["entity_level"], entity)
                self.assertEqual(step["group_by"], dimensions)
                self.assertEqual(step["metrics"], [metric])
                self.assertEqual(step["filters"], filters)

    def test_catalog_plan_does_not_group_by_cell_line_when_it_is_the_metric(self):
        examples = [
            ("各癌种的 isoform 支持细胞系数量如何？", "isoform", ["cancer"]),
            ("Which projects have the most supporting cell lines for gene pairs?", "gene_pair", ["project"]),
        ]
        for question, entity, dimensions in examples:
            with self.subTest(question=question):
                plan = ResearchPlanner(self.registry).plan(question)
                self.assertIsNotNone(plan)
                step = json.loads(plan.steps[0].arguments["plan_json"])["steps"][0]
                self.assertEqual(step["entity_level"], entity)
                self.assertEqual(step["group_by"], dimensions)
                self.assertEqual(step["metrics"], ["supporting_cell_line_count"])

    def test_catalog_plan_recognizes_sample_support_word_order_and_named_entities(self):
        examples = [
            ("每个癌种中样本支持最多的 gene pair 是什么？", ["cancer", "entity_id"]),
            ("统计 BRCA 中各融合基因对的支持样本数前十名。", ["entity_id"]),
        ]
        for question, dimensions in examples:
            with self.subTest(question=question):
                plan = ResearchPlanner(self.registry).plan(question)
                self.assertIsNotNone(plan)
                step = json.loads(plan.steps[0].arguments["plan_json"])["steps"][0]
                self.assertEqual(step["group_by"], dimensions)
                self.assertEqual(step["metrics"], ["supporting_sample_count"])

    def test_semantic_plan_transport_failure_stops_without_model_fallback(self):
        class ResourceUnavailableExecutor(FakeExecutor):
            def execute(self, name, parameters, execution_id):
                from skill_executor import ExecutionRecord, SkillExecutionResult
                self.calls.append((name, parameters))
                return SkillExecutionResult(
                    ExecutionRecord(execution_id, name, "fake", "completed", 0, 1, 0, 10),
                    {
                        "meta": {"execution": "semantic_plan_resource_unavailable", "error_code": "DATA_API_TIMEOUT"},
                        "data": {"execution_error": {"code": "DATA_API_TIMEOUT"}},
                    },
                )

        executor = ResourceUnavailableExecutor(self.registry)
        turn = HermesFusionAgent(self.registry, executor, FakePlanner(self.registry, [])).handle(
            "Show mean reconstructed FFPM by cancer for isoforms.", "zh"
        )
        self.assertEqual(turn.status, "resource_unavailable")
        self.assertIn("DATA_API_TIMEOUT", turn.answer)
        self.assertNotIn("无法给出按癌种", turn.answer)
        self.assertEqual(len(executor.calls), 1)

    def test_semantic_plan_labels_isoforms_without_claiming_they_are_gene_pairs(self):
        from hermes_runtime import _render_semantic_plan
        long_isoform = "A" * 240
        answer = _render_semantic_plan({
            "meta": {"resolved_data_release": "fixture"},
            "data": {"steps": [{
                "query_plan": {"entity_level": "isoform", "group_by": ["entity_id"]},
                "rows": [{"entity_id": long_isoform, "supporting_sample_count": 3}],
            }]},
        }, "zh")
        self.assertIn("异构体", answer)
        self.assertNotIn("融合基因对 " + long_isoform, answer)
        self.assertIn("…", answer)

    def test_new_ambiguous_semantic_phrases_clarify_without_model(self):
        from research_planner import clarification_for_question
        prompts = (
            "哪个癌种融合更多？", "哪些 gene pair 重复性好？", "Find important fusions.",
            "我想看最有价值的结果。", "样本里最常见的异常体是什么？", "哪个融合在正常组织最少？",
            "列出高表达融合。", "最新的 fusion 有哪些？", "这个融合好吗？",
            "比较两个癌种的融合差异。", "帮我筛选有意义的 gene pair。",
        )
        for question in prompts:
            with self.subTest(question=question):
                self.assertIsNotNone(clarification_for_question(question, "zh"))

    def test_fusion_search_zero_rows_has_scoped_absence_statement(self):
        from hermes_runtime import _render_fusion_search
        answer = _render_fusion_search({"data": []}, "zh")
        self.assertIn("当前核心数据库中未检出", answer)
        self.assertIn("不等同于", answer)


if __name__ == "__main__":
    unittest.main()




