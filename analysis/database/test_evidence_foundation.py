from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path


DIRECTORY = Path(__file__).resolve().parent


def load_module(name: str, filename: str):
    specification = importlib.util.spec_from_file_location(name, DIRECTORY / filename)
    assert specification and specification.loader
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


class EvidenceFoundationTests(unittest.TestCase):
    def test_repository_catalog_is_valid_and_complete(self):
        validator = load_module("evidence_catalog_validator", "validate_evidence_catalog.py")
        catalog = json.loads((DIRECTORY / "evidence_catalog.json").read_text(encoding="utf-8"))
        self.assertEqual(validator.validate(catalog), [])
        identifiers = {item["evidence_id"] for item in catalog["evidence_components"]}
        self.assertTrue({
            "DETECTION_SUPPORT_READS", "RECONSTRUCTED_FFPM",
            "RECURRENCE_SAMPLE_COUNT", "RECURRENCE_CELL_LINE_COUNT",
            "STRUCTURAL_CLASS", "NORMAL_BACKGROUND_STATE",
            "SEQUENCE_AVAILABILITY",
        }.issubset(identifiers))

    def test_duplicate_identifier_fails_validation(self):
        validator = load_module("evidence_catalog_validator_duplicate", "validate_evidence_catalog.py")
        catalog = json.loads((DIRECTORY / "evidence_catalog.json").read_text(encoding="utf-8"))
        catalog["evidence_components"].append(dict(catalog["evidence_components"][0]))
        self.assertTrue(any("duplicate evidence_id" in error for error in validator.validate(catalog)))


if __name__ == "__main__":
    unittest.main()
