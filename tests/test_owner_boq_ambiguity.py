"""Independent v0.4.3 synthetic BOQ safety checks; run this file directly."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "examples/owner_review")]
from make_demo import build, file_sha, save_case
from openpyxl import load_workbook
from owner_review import review


class BoqSafety(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "synthetic"
        self.case, _ = build(self.root)

    def edit_book(self, cells):
        path = self.root / "existing-boq.xlsx"
        book = load_workbook(path)
        ws = book["装修安装清单"]
        for cell, value in cells.items():
            ws[cell] = value
        book.save(path)
        book.close()
        self.case["boq"]["sha256"] = file_sha(path)

    def run_case(self):
        return review(self.root, "case.json", pin=save_case(self.root, self.case))

    def finding(self, obj, cells=()):
        f, = (f for f in self.run_case()["boq"]["findings"] if f["object"] == obj)
        if cells:
            self.assertEqual([(e["row"], e["cells"]["quantity"]) for e in f["evidence"]
                              if e.get("sheet") == "装修安装清单"], list(cells))
        return f

    def test_identical_full_duplicate_control(self):
        f = self.finding("AIRLOCK", ((4, "D4"), (5, "D5")))
        self.assertEqual((f["kind"], f["status"], f["no_sum"]),
                         ("DUPLICATE_FULL_BOQ_LINE", "CONFIRMED", True))

    def test_explicit_inclusion_remains_pending(self):
        self.assertEqual(self.finding("FAN-CAB", ((8, "D8"),))["status"], "PENDING")

    def test_explicit_exclusion_is_not_inclusion(self):
        self.edit_book({"G8": "不包含 FAN-CAB 控制柜"})
        f = self.finding("FAN-CAB", ((8, "D8"),))
        self.assertEqual(f["kind"], "REQUIRED_SEPARATE_BOQ_LINE_MISSING")
        self.assertEqual(f["evidence"][1]["mention_disposition"], "explicit_exclusion")

    def test_negation_with_exception_stays_pending(self):
        for feature in ("不包含 FAN-CAB 以外的控制柜", "不含 FAN-CAB，但包含 FAN-CAB 配套"):
            with self.subTest(feature=feature):
                self.edit_book({"G8": feature})
                f = self.finding("FAN-CAB", ((8, "D8"),))
                self.assertEqual(f["status"], "PENDING")
                self.assertEqual(f["evidence"][1]["mention_disposition"], "coverage_not_proven")

    def test_legal_repeat_distinct_work_descriptions(self):
        self.edit_book({"H1": "工作内容", "H4": "设备本体施工",
                        "H5": "联锁接口施工"})
        f = self.finding("AIRLOCK", ((4, "D4"), (5, "D5")))
        self.assertEqual(f["status"], "PENDING")
        self.assertEqual([e["unmodeled_cells"] for e in f["evidence"] if e.get("sheet")],
                         [["H4"], ["H5"]])
        self.assertNotIn("联锁接口施工", str(f))

    def test_row_only_in_unmodeled_column_blocks_absence(self):
        self.edit_book({"H1": "工作内容", "H14": "设备与接口工作见附件"})
        outcomes = self.run_case()["boq"]
        self.assertEqual(outcomes["counts"]["CONFIRMED"], 0)
        pending = next(f for f in outcomes["findings"] if f["kind"] == "BOQ_SOURCE_COVERAGE_PENDING")
        self.assertEqual(pending["evidence"][-1]["unmodeled_cells"], ["H14"])

    def test_partial_split_not_confirmed(self):
        self.edit_book({"D4": 1, "D5": 1})
        self.assertEqual(self.finding("AIRLOCK", ((4, "D4"), (5, "D5")))["status"], "PENDING")

    def test_wrong_issuance_retains_independent_drawing(self):
        self.case["boq"]["issue"] = "DEMO-2026-R2"
        data = self.run_case()
        self.assertEqual(data["drawing"]["counts"]["CONFIRMED"], 1)
        self.assertEqual(data["boq"]["counts"]["CONFIRMED"], 0)
        self.assertEqual(data["boq"]["findings"][0]["kind"], "BOQ_ISSUE_NOT_SAME")

    def test_no_item_scope_evidence_no_confirmed_omission(self):
        self.case["scope_rules"] = [r for r in self.case["scope_rules"] if r["object"] != "CLEAN-LIFT"]
        self.assertEqual(self.finding("CLEAN-LIFT")["status"], "PENDING")


if __name__ == "__main__":
    unittest.main(verbosity=2)
