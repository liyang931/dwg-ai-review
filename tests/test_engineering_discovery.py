"""Regressions for the CAD evidence boundaries used by engineering discovery."""

from pathlib import Path
import sys
import tempfile
import unittest

import ezdxf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from convert_dwg import file_sha256
from engineering_graph import inspect_engineering
from quantity_review import review
from title_inventory import extract_inventory


class TestEngineeringDiscovery(unittest.TestCase):
    def test_closed_frame_grid_ignores_separate_sheet_sequence(self):
        doc = ezdxf.new()
        frame = doc.blocks.new("frame")
        frame.add_lwpolyline([(0, 0), (60, 0), (60, 40), (0, 40)], close=True)
        frame.add_line((20, 0), (20, 40))
        for y in (10, 20, 30):
            frame.add_line((0, y), (60, y))
        for label, y in (("Drawing No.", 5), ("Drawing Title:", 15),
                         ("比 例", 25), ("Sheet No.", 35)):
            frame.add_text(label, dxfattribs={"insert": (2, y), "height": 1.5})
        model = doc.modelspace()
        ref = model.add_blockref(frame.name, (1000, 500))
        for value, y in (("S-101", 505), ("Structural Plan", 515), ("1:50", 525), ("99", 535)):
            model.add_text(value, dxfattribs={"insert": (1030, y), "height": 1.5})
        result = extract_inventory(doc)
        candidate = result["candidates"][0]
        self.assertEqual(result["complete_candidate_count"], 1)
        self.assertEqual(candidate["fields"], {"图名": "Structural Plan", "图号": "S-101", "比例": "1:50"})
        number = candidate["evidence"]["图号"][0]
        self.assertEqual(number["frame_insert_path"][0]["insert_handle"], ref.dxf.handle)
        self.assertEqual(number["insert_path"], [])
        model.add_blockref(frame.name, (1000, 500))
        overlap = extract_inventory(doc)
        self.assertEqual(overlap["complete_candidate_count"], 0)
        self.assertTrue(all(row["status"] == "AMBIGUOUS" for row in overlap["candidates"]))

    def test_scoped_selector_keeps_crossing_representation_unresolved(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "plant.dxf"
            doc = ezdxf.new()
            doc.units = 4
            model = doc.modelspace()
            model.add_line((100, 100), (600, 100), dxfattribs={"layer": "PIPE"})
            crossing = model.add_line((900, 200), (1200, 200), dxfattribs={"layer": "PIPE"})
            model.add_line((1100, 300), (1300, 300), dxfattribs={"layer": "PIPE"})
            doc.saveas(path)
            report = review(path, {"drawing_sha256": file_sha256(path), "groups": [
                {"kind": "pipe", "item_id": "p", "scope": "training-zone", "basis": "centerline",
                 "selector": {"layers": ["PIPE"], "bounds_xy": [0, 0, 1000, 1000]}}]}, {})
        group = report["groups"][0]
        self.assertEqual(group["selected_quantity"], 0.5)
        self.assertIsNone(group["design_total"])
        self.assertEqual(group["rejected"][0]["handle"], crossing.dxf.handle)

    def test_explicit_linear_dimension_is_checked_without_approving_geometry(self):
        doc = ezdxf.new()
        doc.units = 4
        override = doc.modelspace().add_linear_dim(base=(0, 200), p1=(0, 0), p2=(1000, 0),
            text="1100", override={"dimlfac": 1, "dimlunit": 2})
        override.render()
        result = inspect_engineering(doc)
        self.assertEqual(result["dimension_flag_count"], 1)
        self.assertEqual(result["dimension_flags"][0]["difference_mm"], 100)
        self.assertEqual(result["compliance_status"], "UNKNOWN")
