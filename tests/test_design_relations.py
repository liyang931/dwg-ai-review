"""Synthetic design-relationship checks; not code-compliance evidence."""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"scripts"))
from design_relations import review_package


def package():
    return {"snapshot_id":"SYNTHETIC-REV1","inventory_complete":True,
            "drawings":[
                {"drawing_id":"A01","revision":"R1","locator":"title:A01",
                 "details":[],"detail_inventory_complete":True},
                {"drawing_id":"A02","revision":"R1","locator":"title:A02",
                 "details":["D1"],"detail_inventory_complete":True}],
            "required_drawings":[{"drawing_id":"A01","requirement_locator":"synthetic brief"}],
            "references":[{"source_drawing":"A01","target_drawing":"A02",
                           "target_detail":"D1","locator":"A01:callout"}],
            "observations":[
                {"object_id":"B1/F1/door:instance1","attribute":"nominal_width",
                 "basis":"design_nominal","unit":"mm","value_type":"decimal",
                 "value":"900","drawing_id":"A01","locator":"A01:tag"},
                {"object_id":"B1/F1/door:instance1","attribute":"nominal_width",
                 "basis":"design_nominal","unit":"mm","value_type":"decimal",
                 "value":"900.0","drawing_id":"A02","locator":"A02:detail"}]}


class TestRelations(unittest.TestCase):
    def test_consistent(self):
        r=review_package(package())
        self.assertEqual(r["screening_status"],"NO_FLAG")
        self.assertEqual(r["compliance_status"],"UNKNOWN")
        self.assertEqual(r["checks_executed"],3)

    def test_required_missing(self):
        p=package()
        p["required_drawings"].append({"drawing_id":"A03","requirement_locator":"brief"})
        self.assertEqual(review_package(p)["findings"][0]["kind"],"required_drawing_not_found")

    def test_missing_reference_complete(self):
        p=package()
        p["references"][0]["target_drawing"]="A03"
        self.assertEqual(review_package(p)["screening_status"],"FLAG")

    def test_missing_reference_incomplete(self):
        p=package()
        p["inventory_complete"]=False
        p["references"][0]["target_drawing"]="A03"
        self.assertEqual(review_package(p)["screening_status"],"UNKNOWN")

    def test_missing_detail(self):
        p=package()
        p["references"][0]["target_detail"]="D9"
        self.assertEqual(review_package(p)["findings"][0]["kind"],"detail_reference_unresolved")

    def test_incomplete_detail(self):
        p=package()
        p["drawings"][1]["detail_inventory_complete"]=False
        p["references"][0]["target_detail"]="D9"
        self.assertEqual(review_package(p)["screening_status"],"UNKNOWN")

    def test_cross_drawing_conflict(self):
        p=package()
        p["observations"][1]["value"]="1000"
        r=review_package(p)
        self.assertEqual(r["screening_status"],"FLAG")
        self.assertEqual(len(r["findings"][0]["evidence"]),2)

    def test_different_basis_not_conflated(self):
        p=package()
        p["observations"][1].update(basis="measured_clear",value="850")
        self.assertEqual(review_package(p)["screening_status"],"NO_FLAG")

    def test_distinct_object_not_conflated(self):
        p=package()
        p["observations"][1].update(object_id="B1/F2/door:instance1",value="1000")
        self.assertEqual(review_package(p)["screening_status"],"NO_FLAG")

    def test_different_units_unresolved(self):
        p=package()
        p["observations"][1].update(unit="m",value="0.9")
        self.assertEqual(review_package(p)["screening_status"],"UNKNOWN")

    def test_coordinated_envelopes_require_common_registration_and_positive_z_overlap(self):
        p = package()
        a = {"drawing_id": "A01", "discipline": "hvac", "object_id": "route:1",
             "locator": "A01:1", "registration_id": "grid-01",
             "registration_locator": "A01:grid", "vertical_datum": "0.000",
             "basis": "occupied_envelope", "bounds_xyz_mm": [0, 0, 0, 500, 500, 500]}
        b = {**a, "drawing_id": "A02", "discipline": "structure", "object_id": "beam:1",
             "locator": "A02:2", "registration_locator": "A02:grid",
             "bounds_xyz_mm": [100, 100, 450, 600, 600, 750]}
        p["coordination_pairs"] = [{"pair_id": "coordination-1", "envelopes": [a, b]}]
        findings = review_package(p)["findings"]
        self.assertEqual(findings[0]["kind"], "cross_discipline_envelope_overlap")
        self.assertEqual(findings[0]["overlap_xyz_mm"], [400, 400, 50])
        self.assertEqual(findings[0]["compliance_status"], "UNKNOWN")
        b["bounds_xyz_mm"][2] = 500
        self.assertEqual(review_package(p)["findings"], [])
        del b["vertical_datum"]
        self.assertEqual(review_package(p)["screening_status"], "UNKNOWN")

    def test_duplicate_drawing_identity_rejected(self):
        p=package()
        p["drawings"].append(copy.deepcopy(p["drawings"][0]))
        with self.assertRaises(ValueError):
            review_package(p)

    def test_empty_plan_not_pass(self):
        p=package()
        for k in ("drawings","required_drawings","references","observations"):
            p[k]=[]
        self.assertEqual(review_package(p)["screening_status"],"UNKNOWN")

    def test_missing_evidence_rejected(self):
        p=package()
        del p["observations"][0]["locator"]
        with self.assertRaises(ValueError):
            review_package(p)

    def test_nonfinite_rejected(self):
        p=package()
        p["observations"][0]["value"]="NaN"
        with self.assertRaises(ValueError):
            review_package(p)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"synthetic.json"
            p.write_text(json.dumps(package()),encoding="utf-8")
            proc=subprocess.run([sys.executable,str(ROOT/"scripts"/"design_relations.py"),str(p)],
                                capture_output=True,text=True,timeout=20)
            self.assertEqual(proc.returncode,0,proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["compliance_status"],"UNKNOWN")
