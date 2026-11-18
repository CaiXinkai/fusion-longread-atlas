from __future__ import annotations

import unittest
from pathlib import Path

from analysis_sandbox import AnalysisSandbox, SandboxViolation
from hermes_runtime import HermesPlanner
from research_planner import ResearchPlanner, clarification_for_question
from skill_executor import SkillRegistry


SKILLS = Path(__file__).resolve().parent / "skills"


class ResearchRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.registry = SkillRegistry(SKILLS)
        cls.planner = ResearchPlanner(cls.registry, rag_enabled=True)

    def test_synthesis_question_builds_bounded_multi_skill_plan(self):
        plan = self.planner.plan("综合说明BCR-ABL1目前有哪些研究支持")
        self.assertIsNotNone(plan)
        self.assertEqual(plan.entity_id, "BCR|ABL1")
        self.assertGreaterEqual(len(plan.steps), 2)
        self.assertLessEqual(len(plan.steps), 4)
        self.assertEqual(
            {step.skill for step in plan.steps},
            {"research-brief", "fusion-rag-search", "literature-understanding"},
        )

    def test_claim_paragraph_summary_uses_deterministic_research_plan(self):
        plan = self.planner.plan(
            "请基于 Neo4j 图谱和原文段落，总结 EML4-ALK 的文献 Claim，"
            "并区分样本检测、临床关联与功能实验。"
        )
        self.assertIsNotNone(plan)
        self.assertEqual(plan.entity_id, "EML4|ALK")
        self.assertEqual(
            {step.skill for step in plan.steps},
            {"research-brief", "fusion-rag-search", "literature-understanding"},
        )

    def test_plain_literature_lookup_does_not_trigger_multi_step_plan(self):
        self.assertIsNone(self.planner.plan("BCR-ABL1有哪些文献记录？"))

    def test_named_literature_fusion_evidence_does_not_assume_atlas_membership(self):
        plan = self.planner.plan("PTPRK--RSPO3 有哪些临床关联、功能证据和治疗相关证据？")
        self.assertIsNotNone(plan)
        self.assertEqual(plan.intent, "named_fusion_literature_evidence")
        self.assertEqual(plan.entity_id, "PTPRK|RSPO3")
        self.assertEqual([step.skill for step in plan.steps], ["fusion-rag-search", "search-fusions"])
        self.assertEqual(plan.steps[0].arguments["gene_pair_id"], "PTPRK|RSPO3")
        self.assertEqual(plan.steps[1].arguments["query"], "PTPRK--RSPO3")

    def test_rag_step_is_absent_when_feature_is_disabled(self):
        plan = ResearchPlanner(self.registry, rag_enabled=False).plan("综合说明BCR-ABL1目前有哪些研究支持")
        self.assertNotIn("fusion-rag-search", {step.skill for step in plan.steps})

    def test_graph_neighborhood_is_not_duplicated_when_rag_is_enabled(self):
        plan = self.planner.plan("请综合说明 EML4-ALK 的图谱关系和研究支持")
        self.assertNotIn("graph-neighborhood", {step.skill for step in plan.steps})

    def test_legacy_graph_neighborhood_remains_available_without_rag(self):
        plan = ResearchPlanner(self.registry, rag_enabled=False).plan(
            "请综合说明 EML4-ALK 的图谱关系和研究支持"
        )
        self.assertIn("graph-neighborhood", {step.skill for step in plan.steps})

    def test_corpus_literature_question_does_not_require_one_gene_pair(self):
        plan = self.planner.plan("目前的文献涉及哪些基因对？")
        self.assertIsNotNone(plan)
        self.assertEqual(plan.intent, "list_literature_gene_pairs")
        self.assertEqual([step.skill for step in plan.steps], ["literature-gene-pairs"])

    def test_counts_and_latest_literature_event_use_a_deterministic_plan(self):
        plan = self.planner.plan(
            "1、数据库中有多少个 gene pair 和 isoform？2、目前文献最新的融合事件是哪一个融合？数据库是否收录了"
        )
        self.assertIsNotNone(plan)
        self.assertEqual(plan.output, "deterministic_atlas_latest_summary")
        self.assertEqual(
            [step.skill for step in plan.steps],
            ["semantic-query"],
        )
        self.assertEqual(
            plan.steps[0].arguments["operations"],
            ["atlas_counts", "latest_literature_fusion_event"],
        )

    def test_counts_and_breast_literature_pairs_use_one_semantic_query(self):
        plan = self.planner.plan(
            "数据库中有多少个 gene pair 和 isoform？文献中提到的乳腺癌相关的融合基因对都有哪些？"
        )
        self.assertIsNotNone(plan)
        self.assertEqual(plan.output, "deterministic_semantic_query_summary")
        self.assertEqual([step.skill for step in plan.steps], ["semantic-query"])
        self.assertEqual(
            plan.steps[0].arguments["operations"],
            ["atlas_counts", "literature_breast_cancer_fusion_events"],
        )

    def test_cancer_scoped_evidence_question_builds_cross_source_plan(self):
        question = "目前数据库收录的乳腺癌的融合基因，有哪些融合基因被报道和免疫相关通路有关？"
        plan = self.planner.plan(question)
        self.assertIsNotNone(plan)
        self.assertEqual(plan.intent, "cancer_scoped_fusion_evidence")
        self.assertEqual(plan.entity_type, "cancer")
        self.assertEqual(plan.entity_id, "BRCA")
        self.assertEqual([step.skill for step in plan.steps], ["search-fusions", "fusion-rag-search"])
        self.assertEqual(plan.steps[0].arguments["cancer"], "BRCA")
        self.assertIsNone(clarification_for_question(question, "zh"))

    def test_cancer_scoped_evidence_route_is_not_breast_specific(self):
        plan = self.planner.plan("肺腺癌中有哪些融合基因被报道与耐药机制相关？")
        self.assertIsNotNone(plan)
        self.assertEqual(plan.intent, "cancer_scoped_fusion_evidence")
        self.assertEqual(plan.entity_id, "LUAD")

    def test_cell_line_alias_uses_cross_source_evidence_plan(self):
        question = "数据库收录的MCF7中的融合基因，哪些被报道于临床致癌研究？"
        plan = self.planner.plan(question)
        self.assertIsNotNone(plan)
        self.assertEqual(plan.intent, "cell_line_scoped_fusion_evidence")
        self.assertEqual(plan.entity_id, "MCF7")
        self.assertEqual([step.skill for step in plan.steps], ["semantic-plan", "fusion-rag-search"])
        atlas_plan = __import__("json").loads(plan.steps[0].arguments["plan_json"])
        self.assertEqual(atlas_plan["steps"][0]["filters"]["cell_line"], "MCF7")

    def test_unscoped_immune_fusion_list_requires_clarification(self):
        prompt = clarification_for_question("和免疫通路相关的融合基因有哪些？数据库有收录吗？", "zh")
        self.assertIn("口径", prompt)

    def test_ambiguous_scope_requests_clarification(self):
        prompt = clarification_for_question("目前知识图谱有哪些基因对？", "zh")
        self.assertIn("口径", prompt)

    def test_literature_corpus_count_uses_metrics_skill(self):
        plan = self.planner.plan("目前搜集了多少篇论文？")
        self.assertIsNotNone(plan)
        self.assertEqual(plan.intent, "count_literature_corpus_papers")
        self.assertEqual([step.skill for step in plan.steps], ["literature-corpus-metrics"])
        self.assertEqual(plan.steps[0].arguments, {"date_from": None, "date_to": None})

    def test_literature_corpus_count_parses_iso_date_range(self):
        plan = self.planner.plan("2026-01-01 到 2026-03-31 收录多少篇论文？")
        self.assertEqual(plan.steps[0].arguments, {"date_from": "2026-01-01", "date_to": "2026-03-31"})

    def test_sandbox_can_compute_over_returned_json(self):
        outcome = AnalysisSandbox().run(
            "values = [row.get('value', 0) for row in data]\nresult = {'total': sum(values), 'top': max(values)}",
            [{"value": 2}, {"value": 5}],
        )
        self.assertEqual(outcome.result, {"total": 7, "top": 5})

    def test_sandbox_rejects_import_and_file_access(self):
        with self.assertRaises(SandboxViolation):
            AnalysisSandbox().run("import os\nresult = os.listdir('.')", [])
        with self.assertRaises(SandboxViolation):
            AnalysisSandbox().run("result = open('secret').read()", [])

    def test_final_synthesis_requires_an_answer_and_preserves_rag_context(self):
        class Client:
            def __init__(self):
                self.messages = None

            def chat(self, messages, schema):
                self.messages = messages
                self.assert_schema = schema
                return '{"answer":"RAG-grounded synthesis"}'

        client = Client()
        planner = HermesPlanner(self.registry, client)
        action = planner.final_synthesis(
            "Explain EML4-ALK resistance", "en", [],
            [{"skill": "fusion-rag-search", "result": {"passages": [{"doi": "10.1/example", "text": "evidence"}]}}],
        )

        self.assertEqual(action.action, "final")
        self.assertEqual(action.answer, "RAG-grounded synthesis")
        prompt = client.messages[-1]["content"]
        self.assertIn("fusion-rag-search", prompt)
        self.assertIn("10.1/example", prompt)


if __name__ == "__main__":
    unittest.main()

