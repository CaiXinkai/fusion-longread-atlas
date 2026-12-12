from __future__ import annotations

import py_compile
import unittest
from pathlib import Path

from skill_schema import discover_skills, load_skill, split_front_matter
from skill_support import call_data_api


ROOT = Path(__file__).resolve().parent
SKILLS_ROOT = ROOT / "skills"


class SkillPackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.skills = discover_skills(SKILLS_ROOT)

    def test_expected_skill_catalog_is_complete(self):
        self.assertEqual(
            {skill.name for skill in self.skills},
            {
                "atlas-overview", "search-fusions", "gene-pair-details",
                "breakpoint-details", "isoform-details", "fusion-abundance",
                "normal-evidence", "compare-isoforms", "methodology",
                "rank-isoforms",
                "rank-entities", "cancer-landscape", "gene-partners",
                "cell-line-profile", "splice-landscape", "evidence-quality",
                "cell-line-isoform-ranking", "evidence-summary",
                "research-brief", "compare-cell-lines", "cancer-context",
                "graph-neighborhood", "annotation-coverage", "literature-evidence",
                "literature-claim-search", "literature-understanding", "literature-research-brief",
                "literature-gene-pairs", "literature-corpus-metrics", "semantic-aggregate",
                "fusion-rag-search", "latest-literature-fusion-event", "semantic-query", "semantic-plan",
            },
        )

    def test_every_entrypoint_compiles(self):
        for skill in self.skills:
            py_compile.compile(str(skill.entrypoint), doraise=True)

    def test_examples_use_only_declared_parameters(self):
        for skill in self.skills:
            schema = skill.metadata["parameters"]
            allowed = set(schema.get("properties", {}))
            required = set(schema.get("required", []))
            for example in skill.metadata["examples"]:
                arguments = example["arguments"]
                self.assertFalse(set(arguments) - allowed, skill.name)
                self.assertFalse(required - set(arguments), skill.name)

    def test_scripts_do_not_open_databases_or_spawn_processes(self):
        forbidden = ("sqlite3", "subprocess", "os.system", "shell=true", "psycopg")
        for skill in self.skills:
            source = skill.entrypoint.read_text(encoding="utf-8").lower()
            for token in forbidden:
                self.assertNotIn(token, source, f"{skill.name}: {token}")

    def test_model_summary_does_not_expose_entrypoints(self):
        for skill in self.skills:
            self.assertEqual(set(skill.summary()), {"name", "description"})

    def test_external_api_base_is_rejected(self):
        import os
        previous = os.environ.get("FUSION_DATA_API_URL")
        os.environ["FUSION_DATA_API_URL"] = "https://example.org"
        try:
            with self.assertRaises(ValueError):
                call_data_api("GET", "/api/v1/metadata")
        finally:
            if previous is None:
                os.environ.pop("FUSION_DATA_API_URL", None)
            else:
                os.environ["FUSION_DATA_API_URL"] = previous

    def test_malformed_skill_fails_closed(self):
        with self.assertRaises(ValueError):
            split_front_matter("# no front matter")


if __name__ == "__main__":
    unittest.main()
