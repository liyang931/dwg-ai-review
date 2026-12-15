from pathlib import Path
import sys
import tempfile
import unittest

import ezdxf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from component_views import inspect_components
from quantity_review import review


def text(model, value, point):
    return model.add_text(value, dxfattribs={"insert": point, "height": 10})


def add_view(model, name, x):
    model.add_lwpolyline([(x, 0), (x + 800, 0), (x + 800, 500), (x, 500)], close=True)
    text(model, name, (x + 200, 400))


def model_with_legend():
    doc = ezdxf.new(units=4)
    model = doc.modelspace()
    for name, shift, scale in (("A-18", 0, 1), ("X-91", 21, 2)):
        block = doc.blocks.new(name)
        block.add_lwpolyline([(shift, shift), (shift + 10 * scale, shift),
                              (shift + 10 * scale, shift + 10 * scale),
                              (shift, shift + 10 * scale)], close=True)
        block.add_line((shift, shift), (shift + 10 * scale, shift + 10 * scale))
    add_view(model, "图例", 0)
    add_view(model, "送风平面图", 1000)
    add_view(model, "剖面图", 2000)
    model.add_blockref("A-18", (220, 150))
    text(model, "FFU", (245, 150))
    for x in (1300, 2300):
        row = model.add_blockref("X-91", (x, 150))
        row.add_attrib("equipment_id", "FFU-15", (x, 150))
    return doc


class ComponentViewsTests(unittest.TestCase):
    def test_geometry_propagates_across_names_and_reference_is_not_counted(self):
        doc = model_with_legend()
        model = doc.modelspace()
        model.add_blockref("A-18", (4000, 150))
        line = model.add_line((1100, 200), (1250, 200))
        label = text(model, "风管中心线", (1150, 203))
        report = inspect_components(doc, include_details=True)
        self.assertEqual(report["geometry_supported_count"], 3)
        self.assertEqual(report["cross_view_link_count"], 1)
        row = next(row for row in report["observations"] if row["kind"] == "duct")
        self.assertEqual(row["measurement_labels"][0]["handle"], label.dxf.handle)
        self.assertEqual(row["representation"]["handle"], line.dxf.handle)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "drawing.dxf"
            doc.saveas(path)
            measured = {row["kind"]: row for row in review(path, None, {})["view_measurements"]}
        self.assertEqual(measured["fan_filter_unit"]["selected_view_quantity"], 1)
        self.assertEqual(len(measured["fan_filter_unit"]["evidence"][0]["other_view_reference_candidates"]), 1)
        self.assertIsNone(measured["fan_filter_unit"]["design_total"])
        self.assertEqual(measured["duct"]["selected_view_quantity"], 0.15)

    def test_duplicate_and_unit_gate_do_not_return_totals(self):
        doc = model_with_legend()
        doc.modelspace().add_blockref("A-18", (1300, 150))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "drawing.dxf"
            doc.saveas(path)
            view = review(path, None, {})["view_measurements"][0]
            self.assertIsNone(view["selected_view_quantity"])
            self.assertEqual(len(view["duplicate_groups"]), 1)
            doc.units = 0
            doc.saveas(path)
            result = review(path, None, {})
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIsNone(result["view_measurements"][0]["selected_view_quantity"])

    def test_conflicting_legend_and_multiple_captions_remain_unresolved(self):
        doc = model_with_legend()
        model = doc.modelspace()
        model.add_blockref("A-18", (220, 100))
        text(model, "蝶阀", (245, 100))
        text(model, "系统图", (1220, 390))
        report = inspect_components(doc)
        self.assertEqual(report["views_count"], 2)
        self.assertEqual(report["geometry_supported_count"], 0)
        self.assertGreater(report["unresolved_counts"]["conflicting_symbol_evidence"], 0)

    def test_equipment_schedule_links_only_exact_codes_without_counting(self):
        doc = model_with_legend()
        m = doc.modelspace()
        text(m, "设备编号", (50, 300))
        text(m, "(L×W×H)mm", (200, 280))
        for y, code in [(250, "X-91"), (220, "X-09")]:
            text(m, code, (50, y))
            text(m, "600x300x210", (200, y))
        m.add_blockref("X-91", (380, 150))
        result = inspect_components(doc)["equipment_schedule"]
        self.assertEqual(result["row_count"], 2)
        first, second = result["rows"]
        self.assertEqual(first["by_view_kind"], {"plan": 1, "section": 1})
        self.assertEqual(first["label_lwh_mm"], [600, 300, 210])
        self.assertEqual(second["link"], "unresolved")
        text(m, "X-91", (50, 190))
        text(m, "500x300x210", (200, 190))
        rows = inspect_components(doc)["equipment_schedule"]["rows"]
        self.assertEqual(rows[0]["link"], "ambiguous_schedule")
        self.assertNotIn("examples", rows[0])

    def test_schedule_missing_units_and_competing_sizes(self):
        doc = model_with_legend()
        m = doc.modelspace()
        text(m, "Equipment ID", (50, 300))
        for y, code in [(250, "X-91"), (220, "X-09")]:
            text(m, code, (50, y))
            text(m, "600x300x210", (200, y))
        self.assertFalse(inspect_components(doc)["equipment_schedule"]["rows"])
        text(m, "LxWxH mm", (200, 280))
        text(m, "600x500x210", (201, 250))
        result = inspect_components(doc)["equipment_schedule"]
        self.assertFalse(result["rows"])
        self.assertEqual(result["unresolved"]["unpaired_or_ambiguous_tags"], 1)

    def test_remote_base_point_and_nonzero_block_origin(self):
        doc = model_with_legend()
        m = doc.modelspace()
        block = doc.blocks.new("shifted", base_point=(500, 0))
        block.add_lwpolyline([(1500, 0), (1520, 0), (1520, 10), (1500, 10)], close=True)
        e = m.add_blockref("shifted", (200, 200))
        from engineering_graph import symbol_bounds
        from quantity_review import select_rule
        self.assertEqual(symbol_bounds(e, {}).bounds, (1200, 200, 1220, 210))
        group = {"basis": "insert_count", "selector": {"layers": ["0"],
                 "block_names": ["shifted"], "bounds_xy": [1000, 0, 1800, 500]}}
        self.assertEqual(select_rule(m, group), ([e.dxf.handle], []))
        e.dxf.rotation = 90
        e.dxf.xscale = -1
        self.assertAlmostEqual(symbol_bounds(e, {}).bounds[1], -820)
        block.add_text("unsupported")
        self.assertIsNone(symbol_bounds(e, {}))

    def test_legend_row_conflicts_with_exact_name(self):
        doc = model_with_legend()
        m = doc.modelspace()
        text(m, "设备编号", (50, 300))
        text(m, "Symbol", (140, 300))
        text(m, "(L×W×H)mm", (200, 280))
        for y, code in [(250, "X-91"), (220, "X-09")]:
            text(m, code, (50, y))
            text(m, "600x300x210", (200, y))
        m.add_blockref("X-91", (109, 189))
        report = inspect_components(doc)["equipment_schedule"]
        self.assertEqual(report["unresolved"]["legend_code_conflict"], 2)
        first, second = report["rows"]
        self.assertEqual(first["competing_rows"], ["X-09"])
        self.assertEqual(sum(second["legend"]["plan_representations"].values()), 1)
        self.assertNotIn("representation_count", first)

    def test_alias_search_keeps_mirror_separate_from_identity(self):
        doc = model_with_legend()
        m = doc.modelspace()
        text(m, "设备编号", (50, 300))
        text(m, "Symbol", (140, 300))
        text(m, "(L×W×H)mm", (200, 280))
        for y, code in [(250, "Y-01"), (220, "Y-02")]:
            text(m, code, (50, y))
            text(m, "600x300x210", (200, y))
        m.add_blockref("A-18", (135, 245))
        b = doc.blocks.new("mirror")
        b.add_lwpolyline([(0, 0), (10, 0), (10, 10), (0, 10)], close=True)
        b.add_line((10, 0), (0, 10))
        m.add_blockref("mirror", (1420, 180))
        m.add_blockref("mirror", (1460, 180), dxfattribs={"xscale": 2})
        def first():
            return inspect_components(doc)["equipment_schedule"]["rows"][0]["legend"]
        result = first()
        self.assertEqual(result["shape_search"]["other_definition_references"], 2)
        self.assertEqual(result["plan_representations"], {})
        m.add_blockref("mirror", (135, 215))
        self.assertEqual(first()["shape_search"]["status"], "ambiguous")
