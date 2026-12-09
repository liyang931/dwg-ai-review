"""Regression tests for explicit CAD selections and BoQ quantity provenance."""
from pathlib import Path
import sys
import tempfile
import unittest

import ezdxf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from quantity_review import file_sha256, review


class QuantityReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "source.dxf"
        self.doc = ezdxf.new()
        self.doc.units = 4
        self.model = self.doc.modelspace()
        self.row = {"quantity_source": "boq", "source_locator": "sheet!G5",
                    "scope": "F1", "basis": "centerline", "unit": "mm", "quantity": "3000"}

    def run_selection(self, entities, basis="centerline"):
        self.doc.saveas(self.path)
        profile = {"drawing_sha256": file_sha256(self.path), "groups": [
            {"kind": "duct", "basis": basis, "item_id": "item",
             "scope": "F1", "handles": [e.dxf.handle for e in entities]}]}
        return review(self.path, profile, {"item": [self.row]})["groups"][0]

    def test_exact_length_with_unit_conversion_and_no_site_inference(self):
        line = self.model.add_line((0, 0), (3500, 0))
        result = self.run_selection([line])
        self.assertEqual(result["selected_quantity"], 3.5)
        self.assertEqual(result["comparison"]["drawing_minus_boq"], "0.500")
        self.assertIsNone(result["design_total"])
        self.assertIsNone(result["site_actual_quantity"])

    def test_duplicate_line_polyline_blocks_delta(self):
        line = self.model.add_line((1000, 0), (0, 0))
        polyline = self.model.add_lwpolyline([(0, 0), (1000, 0), (2000, 0)])
        result = self.run_selection([line, polyline])
        self.assertEqual(len(result["duplicate_groups"]), 1)
        self.assertEqual(result["comparison"]["reason"], "drawing_measurement_incomplete")

    def test_incompatible_units_and_actual_data_are_not_boq(self):
        line = self.model.add_line((0, 0), (3500, 0))
        self.row["unit"] = "m²"
        self.assertEqual(self.run_selection([line])["comparison"]["reason"], "incompatible_unit")
        self.row["quantity_source"] = "site_actual"
        self.assertEqual(self.run_selection([line])["comparison"]["reason"], "quantity_source_is_not_boq")

    def test_unknown_units_block_real_measurement(self):
        self.doc.units = 0
        result = self.run_selection([self.model.add_line((0, 0), (3500, 0))])
        self.assertIsNone(result["selected_quantity"])
        self.assertEqual(result["comparison"]["reason"], "drawing_measurement_incomplete")

    def test_closed_outline_area_and_invalid_polygon(self):
        self.row.update(basis="gross_outline", unit="m2", quantity="3")
        rect = self.model.add_lwpolyline([(0, 0), (2000, 0), (2000, 3000), (0, 3000)], close=True)
        self.assertEqual(self.run_selection([rect], "gross_outline")["selected_quantity"], 6)
        bowtie = self.model.add_lwpolyline([(0, 0), (2000, 3000), (2000, 0), (0, 3000)], close=True)
        self.assertEqual(self.run_selection([bowtie], "gross_outline")["rejected"][0]["reason"],
                         "invalid_outline")
