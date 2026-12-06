from __future__ import annotations

import unittest

from evaluation.freeze_gold_standard import build_gold, parse_decisions


def primary(index: int) -> dict:
    return {"id": f"real-{index:02d}"}


def contrast(index: int) -> dict:
    return {"id": f"contrast-{index:02d}"}


class FreezeGoldStandardTests(unittest.TestCase):
    def test_freezes_caveat_and_quarantines_metadata_mismatch(self):
        decisions = parse_decisions("\n".join(
            [f"P{i:02d}=ACCEPT_PRIMARY_WITH_CAVEAT" if i == 8 else f"P{i:02d}=ACCEPT_PRIMARY" for i in range(1, 11)] +
            [f"R{i:02d}=CONFIRM_REJECT" for i in range(1, 11)]
        ))
        records, report = build_gold([primary(i) for i in range(1, 11)], [contrast(i) for i in range(1, 11)], decisions, {"P10"})
        self.assertEqual(len(records), 20)
        self.assertEqual(report["benchmark_eligible_records"], 19)
        self.assertEqual(report["caveated_items"], ["P08"])
        self.assertEqual(report["quarantined_items"], ["P10"])

    def test_rejects_missing_human_decisions(self):
        with self.assertRaisesRegex(ValueError, "Missing human adjudication"):
            build_gold([primary(i) for i in range(1, 11)], [contrast(i) for i in range(1, 11)], {}, set())


if __name__ == "__main__":
    unittest.main()
