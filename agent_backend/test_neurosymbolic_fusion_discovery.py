from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "analysis" / "pipeline" / "literature_knowledge" / "bin"
import sys
sys.path.insert(0, str(BIN))

SPEC = importlib.util.spec_from_file_location(
    "neurosymbolic_discover_fusions", BIN / "neurosymbolic_discover_fusions.py",
)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

from neurosymbolic_evidence import NeuralFusionMention  # noqa: E402


class NeuralFusionDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.passage = {
            "article_id": "article:1", "passage_id": "passage:1", "ordinal": 0,
            "text": "An EML4-ALK fusion was detected in the tumour.",
        }
        self.candidate = NeuralFusionMention(
            article_id="article:1", left_gene_text="EMAP4", right_gene_text="ALK",
            evidence_quote="EML4-ALK fusion", passage_id="passage:1",
            neural_confidence=0.9, model_name="test-model",
        )

    def test_dictionary_alias_normalizes_neural_candidate(self):
        with tempfile.TemporaryDirectory() as directory:
            dictionary = Path(directory) / "genes.tsv"
            dictionary.write_text(
                "symbol\tstandard_id\tgene_type\taliases\n"
                "EML4\tHGNC:1316\tprotein_coding\tEMAP4\n"
                "ALK\tHGNC:427\tprotein_coding\tCD246\n",
                encoding="utf-8",
            )
            entity, mention, audit = MODULE.entity_and_mention(
                self.candidate, self.passage, MODULE.load_symbol_index(dictionary),
            )
        self.assertEqual(entity["label"], "EML4--ALK")
        self.assertEqual(mention["sentence"], "EML4-ALK fusion")
        self.assertEqual(audit["state"], "AUTO_GROUNDED_NORMALIZED")

    def test_ambiguous_or_unknown_symbol_is_not_projected_as_entity(self):
        entity, mention, audit = MODULE.entity_and_mention(
            self.candidate, self.passage, {"EMAP4": None, "ALK": "ALK"},
        )
        self.assertIsNone(entity)
        self.assertIsNone(mention)
        self.assertEqual(audit["state"], "AUTO_UNRESOLVED_SYMBOL")

    def test_passage_budget_is_deterministic_per_article(self):
        passages = [
            {"article_id": "article:1", "passage_id": f"p:{index}", "ordinal": index, "text": "text"}
            for index in range(4)
        ]
        selected = MODULE.selected_passages(passages, 2)
        self.assertEqual([row["passage_id"] for row in selected], ["p:0", "p:1"])


if __name__ == "__main__":
    unittest.main()
