"""Focused synthetic drawing-isolation regression."""
import sys
import tempfile
import unittest
from pathlib import Path

import ezdxf

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "scripts"), str(REPO / "examples" / "owner_review")]
from make_demo import file_sha, save_case
from owner_review import review


class ScopeFacts(unittest.TestCase):
    def run_pair(self, a, b, **other):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            drawings = []
            for idx, txt in enumerate((a, b)):
                file = f"synthetic-{idx}.dxf"
                d = ezdxf.new()
                d.header["$INSUNITS"] = 4
                d.layers.new("TEST")
                d.modelspace().add_text("COMMON-01 | " + txt, dxfattribs={"layer": "TEST", "insert": (10, 20)})
                d.saveas(root / file)
                record = dict(file=file, sha256=file_sha(root / file), drawing=f"D-{idx}", revision="R1",
                              issue="I1", scope="S1", floor="1F", axes="A/1", layout="Model", layer="TEST",
                              role="parameters")
                drawings.append({**record, **other} if idx else record)
            pin = save_case(root, dict(schema="owner-review-case/1", issue="I1", drawings=drawings))
            result = review(root, "case.json", track="drawing", pin=pin)
            self.assertEqual(result["boq"]["status"], "NOT_RUN")
            self.assertNotIn("intake_error", result)
            return result["drawing"]

    def test_units_equivalent_with_locators(self):
        r = self.run_pair("额定输入功率=37 kW", "额定输入功率=37000 W")
        self.assertEqual(r["counts"], {"CONFIRMED": 0, "PENDING": 0, "MATCHED": 1})
        f, = r["findings"]
        self.assertEqual(f["canonical_values"], ["37000", "37000"])
        self.assertEqual({e["drawing"] for e in f["evidence"]}, {"D-0", "D-1"})
        self.assertTrue(all(e["handle"] and e["xy"] == [10.0, 20.0] for e in f["evidence"]))

    def test_conflicting_values_in_same_scope_are_detected(self):
        r = self.run_pair("额定输入功率=37 kW", "额定输入功率=45 kW")
        self.assertEqual(r["counts"]["CONFIRMED"], 1)

    def test_same_id_different_floor_and_scope_not_joined(self):
        r = self.run_pair("额定输入功率=37 kW", "额定输入功率=45 kW", scope="S2", floor="2F")
        self.assertEqual(r["counts"], {"CONFIRMED": 0, "PENDING": 2, "MATCHED": 0})

    def test_same_id_different_scope_same_floor_not_joined(self):
        r = self.run_pair("额定输入功率=37 kW", "额定输入功率=45 kW", scope="S2", axes="B/2")
        self.assertEqual(r["counts"], {"CONFIRMED": 0, "PENDING": 2, "MATCHED": 0})

    def test_conflicting_floors_with_same_scope_do_not_compare(self):
        r = self.run_pair("额定输入功率=37 kW", "额定输入功率=45 kW", floor="2F")
        self.assertEqual(r["counts"]["CONFIRMED"], 0)
        self.assertEqual(r["counts"]["MATCHED"], 0)
        self.assertTrue(any("scope_floor_axes_inconsistent" in f.get("reasons", []) for f in r["findings"]))

    def test_same_dimension_different_fields_do_not_compare(self):
        r = self.run_pair("排风量=6 m³/min", "排气量=6 m³/min")
        self.assertEqual(r["counts"], {"CONFIRMED": 0, "PENDING": 2, "MATCHED": 0})
        self.assertEqual({f["field"] for f in r["findings"]}, {"ventilation_flow", "compressed_air_delivery"})


if __name__ == "__main__":
    unittest.main()
