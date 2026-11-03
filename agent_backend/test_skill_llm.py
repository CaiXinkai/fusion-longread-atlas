from __future__ import annotations

import json
import unittest
from pathlib import Path

from skill_executor import SkillRegistry
from skill_llm import (
    OllamaClient,
    OllamaUnavailable,
    SkillModel,
    SkillPlan,
    fallback_plan,
    out_of_scope_answer,
)


SKILLS = Path(__file__).resolve().parent / "skills"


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


class SkillModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.registry = SkillRegistry(SKILLS)

    def test_planner_sees_only_compact_catalog_then_validates_arguments(self):
        client = FakeClient([
            json.dumps({"skill": "atlas-overview", "reason": "count question"}),
            json.dumps({"arguments": {}, "reason": "no parameters required"}),
        ])
        model = SkillModel(self.registry, client)
        plan = model.plan("数据库中有多少个 isoform？")
        self.assertEqual(plan.skill, "atlas-overview")
        self.assertEqual(plan.source, "ollama")
        prompt = client.calls[0][0][-1]["content"]
        self.assertIn("atlas-overview", prompt)
        self.assertNotIn("Run this Skill", prompt)
        self.assertNotIn("scripts/query.py", prompt)
        argument_prompt = client.calls[1][0][-1]["content"]
        self.assertIn("Run this Skill", argument_prompt)
        self.assertIn("parameter_schema", argument_prompt)

    def test_unknown_skill_and_invalid_arguments_fail_after_repair(self):
        client = FakeClient([
            json.dumps({"skill": "run-sql", "reason": "bad"}),
            json.dumps({"skill": "atlas-overview", "reason": "retry selection"}),
            json.dumps({"arguments": {"extra": 1}, "reason": "bad"}),
            json.dumps({"arguments": {"extra": 1}, "reason": "still bad"}),
        ])
        model = SkillModel(self.registry, client)
        with self.assertRaises(OllamaUnavailable):
            model.plan("删除数据库", allow_fallback=False)

    def test_selected_skill_instructions_are_loaded_only_for_answer(self):
        client = FakeClient(["数据库包含经过工具返回的实体计数。"])
        model = SkillModel(self.registry, client)
        plan = SkillPlan("atlas-overview", {}, "ollama")
        output = {"meta": {"data_release": {"run_id": "r1"}}, "data": {"counts": {"gene_pair": 1}}}
        answer = model.answer("数据库多大？", "zh", plan, output)
        self.assertIn("实体计数", answer)
        prompt = client.calls[0][0][-1]["content"]
        self.assertIn("Run this Skill", prompt)
        self.assertIn("r1", prompt)
        self.assertIn("requested_language", prompt)

    def test_answer_falls_back_when_ollama_is_unavailable(self):
        client = FakeClient([OllamaUnavailable("offline")])
        model = SkillModel(self.registry, client)
        plan = SkillPlan("atlas-overview", {}, "fallback")
        output = {"meta": {}, "data": {"counts": {"gene_pair": 10, "breakpoint": 20, "isoform": 30}}}
        answer = model.answer("多少？", "zh", plan, output)
        self.assertIn("10 个 gene pair", answer)
        self.assertIn("30 个 isoform", answer)

    def test_deterministic_fallback_gold_questions(self):
        cases = {
            "数据库中有多少个 gene pair 和 isoform？": "atlas-overview",
            "Give me an overview of the atlas": "atlas-overview",
            "EML4-ALK 在数据库里吗？": "search-fusions",
            "BCR-ABL1 有哪些文献记录？": "literature-evidence",
            "BCR-ABL1 有哪些功能研究？": "literature-claim-search",
            "按癌种统计gene pair数量前5名": "semantic-aggregate",
            "高置信融合是否代表致癌？": "methodology",
            "正常证据中的未检出是什么意思？": "methodology",
            "What does absence from tested normal data mean?": "methodology",
            "参考引导序列是实验验证的全长吗？": "methodology",
            "RECONSTRUCTED_FFPM 如何计算？": "methodology",
            "数据库中在最多细胞系中出现的 isoform 是哪一个？": "rank-isoforms",
            "Which isoform occurs in the most cell lines?": "rank-isoforms",
            "在最多个癌细胞系中出现的isoform是哪个": "rank-isoforms",
            "支持 reads 最高的前10个 breakpoint": "rank-entities",
            "各癌种的融合图谱如何？": "cancer-landscape",
            "ALK 有哪些融合伙伴？": "gene-partners",
            "K562 细胞系中有哪些融合？": "cell-line-profile",
            "MCF7中有多少鉴定出来的isoform？": "cell-line-profile",
            "fusion isoform 剪接类型分布如何？": "splice-landscape",
            "数据库的证据完整性怎么样？": "evidence-quality",
            "EML4-ALK的证据摘要和等级是什么？": "evidence-summary",
            "仅MCF7细胞系中且表达最高的isoform是哪个？": "cell-line-isoform-ranking",
            "列出MCF7中pooled FFPM最高的前10个isoform": "cell-line-isoform-ranking",
            "给我 EML4-ALK 的研究简报和综合证据": "research-brief",
            "比较 MCF7 和 K562 细胞系的融合图谱": "compare-cell-lines",
            "Give the fusion context for LUAD": "cancer-context",
            "查看 EML4-ALK 的证据图谱关系": "graph-neighborhood",
            "外部注释和 domain 预测导入了吗？": "annotation-coverage",
        }
        for question, expected in cases.items():
            with self.subTest(question=question):
                plan = fallback_plan(question, self.registry)
                self.assertEqual(plan.skill, expected)
                self.assertEqual(plan.source, "fallback")

    def test_ffpm_methodology_fallback_uses_controlled_topic(self):
        plan = fallback_plan("RECONSTRUCTED_FFPM 如何计算？", self.registry)
        self.assertEqual(plan.skill, "methodology")
        self.assertEqual(plan.arguments, {"topic": "ffpm"})

    def test_cell_line_isoform_count_does_not_route_to_global_overview(self):
        plan = fallback_plan("MCF7中有多少鉴定出来的isoform？", self.registry)
        self.assertEqual(plan.skill, "cell-line-profile")
        self.assertEqual(plan.arguments["cell_line"], "MCF7")

    def test_reviewed_research_ranking_bypasses_busy_model(self):
        client = FakeClient([])
        model = SkillModel(self.registry, client)
        plan = model.plan("数据库中在最多癌症细胞系中复发的前10个 gene pair 是什么？")
        self.assertEqual(plan.skill, "rank-entities")
        self.assertEqual(plan.source, "deterministic")
        self.assertEqual(client.calls, [])

    def test_custom_platform_aggregation_bypasses_skill_router_for_nl2sql(self):
        client = FakeClient([])
        model = SkillModel(self.registry, client)
        plan = model.plan("在癌症队列中按测序平台分组，列出样本数和平均 mapping rate，取前5组。")
        self.assertIsNone(plan.skill)
        self.assertEqual(plan.source, "nl2sql-candidate")
        self.assertEqual(client.calls, [])

    def test_deterministic_ranking_has_natural_language_without_model(self):
        client = FakeClient([])
        model = SkillModel(self.registry, client)
        plan = SkillPlan("rank-entities", {"entity_level": "gene_pair", "metric": "cancer_cell_lines", "limit": 10}, "deterministic")
        output = {"meta": {"ranking": {"entity_level": "gene_pair", "metric": "cancer_cell_lines"}}, "data": [{"fusion_name": "EML4--ALK", "ranking_value": 5}]}
        answer = model.answer("前10个", "zh", plan, output)
        self.assertIn("EML4--ALK", answer)
        self.assertIn("5", answer)
        self.assertEqual(client.calls, [])

    def test_evidence_summary_preserves_components_in_answer(self):
        client = FakeClient([])
        model = SkillModel(self.registry, client)
        plan = model.plan("EML4-ALK的证据摘要和等级是什么？")
        output = {"meta": {}, "data": {
            "fusion_name": "EML4--ALK", "evidence_tier": "OBSERVATIONAL_TIER_B",
            "cancer_sample_count": 4, "cancer_cell_line_count": 1, "cancer_type_count": 1,
            "total_support_reads": 450, "pooled_reconstructed_ffpm": 4.956463,
            "observational_breadth": "REPLICATED_SAMPLE_CONTEXT",
            "evidence_completeness": "COMPLETE",
            "normal_evidence_status": "NOT_DETECTED_IN_TESTED_NORMAL_DATA",
        }}
        answer = model.answer("证据摘要", "zh", plan, output)
        self.assertIn("OBSERVATIONAL_TIER_B", answer)
        self.assertIn("450", answer)
        self.assertIn("不是致病性", answer)
        self.assertEqual(client.calls, [])

    def test_literature_evidence_has_bounded_answer_without_model(self):
        client = FakeClient([])
        model = SkillModel(self.registry, client)
        plan = model.plan("BCR-ABL1 有哪些文献记录？")
        output = {"meta": {}, "data": {
            "gene_pair": {"gene_pair_id": "BCR|ABL1", "fusion_name": "BCR--ABL1"},
            "mention_count": 143,
            "distinct_source_record_count": 60,
            "mentions": [{
                "doi": "10.1000/example", "title": "Example paper",
                "sentence": "The BCR::ABL1 fusion was detected.",
                "review_decision": "AUTO_KEEP_MENTION", "license": "cc-by",
            }],
        }}
        answer = model.answer("文献记录", "zh", plan, output)
        self.assertEqual(plan.skill, "literature-evidence")
        self.assertIn("143 条提及", answer)
        self.assertIn("10.1000/example", answer)
        self.assertIn("不是存在性", answer)
        self.assertEqual(client.calls, [])

    def test_out_of_scope_is_bilingual(self):
        self.assertIn("不在", out_of_scope_answer("zh"))
        self.assertIn("outside", out_of_scope_answer("en"))

    def test_external_ollama_url_is_rejected(self):
        with self.assertRaises(ValueError):
            OllamaClient(base_url="https://example.org", retries=0)

    def test_result_is_bounded_before_model_prompt(self):
        client = FakeClient(["ok"])
        model = SkillModel(self.registry, client)
        model.max_result_chars = 50
        plan = SkillPlan("atlas-overview", {}, "ollama")
        model.answer("overview", "en", plan, {"meta": {}, "data": {"large": "x" * 500}})
        content = json.loads(client.calls[0][0][-1]["content"])
        self.assertTrue(content["result_truncated"])
        self.assertLessEqual(len(content["skill_result_json"]), 50)


if __name__ == "__main__":
    unittest.main()
