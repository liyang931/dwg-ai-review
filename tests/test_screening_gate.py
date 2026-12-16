"""Synthetic regression cases. No GB threshold is certified by these tests."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import ezdxf
from evaluate_calibration import validate_confirmed_claims

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


class TestGeometryGate(unittest.TestCase):
    def run_dxf(self, script, units, configure, *args):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "synthetic.dxf"
            doc = ezdxf.new("R2010")
            doc.header["$INSUNITS"] = units
            configure(doc)
            doc.saveas(path)
            p = subprocess.run([sys.executable, str(SCRIPTS / script),
                                str(path), *args, "--json"],
                               capture_output=True, text=True, timeout=30)
            return p.returncode, json.loads(p.stdout)

    @staticmethod
    def walls(doc):
        m = doc.modelspace()
        m.add_line((0, 0), (1000, 0), dxfattribs={"layer": "WALL"})
        m.add_line((1900, 0), (3000, 0), dxfattribs={"layer": "WALL"})

    def test_wrong_units_width(self):
        code, result = self.run_dxf("check_clear_width.py", 6, self.walls)
        self.assertEqual(code, 2)
        self.assertIsNone(result["passed"])
        self.assertEqual(result["compliance_status"], "UNKNOWN")

    def test_empty_width(self):
        code, result = self.run_dxf("check_clear_width.py", 4, lambda d: None)
        self.assertEqual(code, 2)
        self.assertIsNone(result["passed"])

    def test_no_candidate_width(self):
        code, result = self.run_dxf(
            "check_clear_width.py", 4,
            lambda d: d.modelspace().add_line((0,0),(1000,0),
                                               dxfattribs={"layer":"WALL"}))
        self.assertEqual(code, 2)
        self.assertEqual(result["screening_status"], "UNKNOWN")

    def test_width_candidate_no_flag_not_compliant(self):
        code, result = self.run_dxf("check_clear_width.py", 4, self.walls)
        self.assertEqual(code, 0)
        self.assertEqual(result["screening_status"], "NO_FLAG")
        self.assertEqual(result["compliance_status"], "UNKNOWN")
        self.assertEqual(result["candidate_counts"]["doors"], 1)

    def test_nonfinite_threshold(self):
        code, result = self.run_dxf("check_clear_width.py", 4, self.walls,
                                    "--min-width", "nan")
        self.assertEqual(code, 2)
        self.assertIsNone(result["passed"])

    def test_wrong_units_egress(self):
        code, result = self.run_dxf("check_egress_distance.py", 1, self.walls,
                                    "--category", "丙类", "--fire-rating", "一级",
                                    "--floors", "多层")
        self.assertEqual(code, 2)
        self.assertEqual(result["compliance_status"], "UNKNOWN")


class TestMultiReference(unittest.TestCase):
    def setUp(self):
        self.rules = [
            {"rule_id": "R1", "standard": "GB 12345-2020", "clause": "§1.1.1",
             "version": "GB 12345-2020", "status": "verified"},
            {"rule_id": "R2", "standard": "GB 12345-2020", "clause": "§1.1.2",
             "version": "GB 12345-2020", "status": "verified"}]
        self.claims = [{"id": "synthetic", "result": "成立",
                        "standard": "GB 12345-2020", "clause": "§1.1.1",
                        "required_rule_refs": [
                            {k:r[k] for k in ("rule_id","standard","clause")}
                            for r in self.rules]}]

    def test_both_required(self):
        self.assertFalse(validate_confirmed_claims(self.claims, self.rules))
        self.assertTrue(validate_confirmed_claims(self.claims, self.rules[:1]))

    def test_second_pending(self):
        self.rules[1]["status"] = "pending"
        self.assertTrue(validate_confirmed_claims(self.claims, self.rules))

    def test_no_confirmed_cannot_pass(self):
        self.assertTrue(validate_confirmed_claims([], self.rules))

    def test_missing_refs(self):
        self.claims[0].pop("required_rule_refs")
        self.assertTrue(validate_confirmed_claims(self.claims, self.rules))
