"""Synthetic-only regressions: geometry membership and independent identity."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import ezdxf
from ezdxf.xclip import XClip

from synthetic_agent_case import make_case
from test_component_views import add_view, text
from component_views import inspect_components
from convert_dwg import file_sha256
from quantity_review import view_measurements
from review_agent import run
from review_snapshot import case_pin

ROOT = Path(__file__).resolve().parents[1]


def issue_case(folder, mutate, *, goal="cross_view_count", overrides=None):
    """Issue a fresh synthetic drawing and synthetic reference, never repin a real report."""
    folder.mkdir()
    make_case(folder, goal=goal)
    path = folder / "drawing.dxf"
    doc = ezdxf.readfile(path)
    mutate(doc)
    doc.saveas(path)
    for filename in ("scope.json", "reference.json"):
        path2 = folder / filename
        data = json.loads(path2.read_bytes())
        data["drawing_sha256"] = file_sha256(path)
        data.update((overrides or {}).get(filename, {}))
        path2.write_text(json.dumps(data), encoding="utf-8")
    return case_pin(folder)


def extra(x):
    return lambda doc: doc.modelspace().add_blockref("X-91", (x, 150))


class PlanScope(unittest.TestCase):
    def case(self, mutate, goal="cross_view_count", *, overrides=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name) / "case"
        pin = issue_case(folder, mutate, goal=goal, overrides=overrides)
        return folder, pin

    def check(self, mutate, verified=False, goal="cross_view_count", *, overrides=None):
        folder, pin = self.case(mutate, goal, overrides=overrides)
        res = run(folder, pin)
        self.assertEqual(res["compliance_status"], "UNKNOWN")
        if not verified:
            self.assertEqual(res["status"], "UNKNOWN", res.get("status"))
            self.assertNotIn("candidate", res)
        else:
            self.assertEqual(res["status"], "CANDIDATE_VERIFIED", res.get("reason"))
            if goal == "cross_view_identity":
                self.assertNotIn("quantity", res["candidate"])
            else:
                self.assertEqual(res["candidate"]["quantity"], 1)
        return res

    def test_cli_extra_symbol_one_mm_either_side_never_verifies_subtotal(self):
        for x in (1001, 1000, 999):
            with self.subTest(x=x):
                folder, pin = self.case(extra(x))
                p = subprocess.run([sys.executable, str(ROOT / "scripts/review_cli.py"),
                                    str(folder), "--pin", pin], capture_output=True,
                                   timeout=40, encoding="utf-8")
                result = json.loads(p.stdout)
                self.assertEqual((p.returncode, result["status"]), (2, "UNKNOWN"))
                self.assertNotIn("candidate", result)
                self.assertEqual(result["reason"], "plan_measurement_incomplete_or_ambiguous")
                event = result["trace"][-1]
                self.assertEqual(event["tool"], "measure_plan")
                self.assertNotIn("quantity", event)
                original = ezdxf.readfile(folder / "drawing.dxf")
                untagged, = [ref for ref in original.modelspace().query('INSERT[name=="X-91"]')
                             if not ref.attribs]
                self.assertEqual(event["rejected"][0]["handle"], untagged.dxf.handle)

    def test_assignment_uses_geometry_not_basepoint_or_attribute_location(self):
        def move(doc):
            plan = doc.modelspace().query('INSERT[name=="X-91"]')[0]
            plan.dxf.insert = (999, 150)
            # The visible outline belongs to the plan. The ID text is not its footprint.
            plan.attribs[0].dxf.insert = (850, 150)
        self.check(move, True)

    def test_crossing_fails_only_intersected_view_and_role(self):
        def scene(doc):
            model = doc.modelspace()
            extra(977)(doc)  # geometry x = 998..1018; base point outside
            add_view(model, "送风平面图", 3000)
            model.add_blockref("X-91", (3250, 150))
            doc.layers.new("equipment")
            doc.blocks.new("E").add_circle((0, 0), 10)
            model.add_blockref("E", (1500, 250), dxfattribs={"layer": "equipment"})
        self.check(scene)
        self.check(scene, True, "cross_view_identity")
        folder, _ = self.case(scene)
        doc = ezdxf.readfile(folder / "drawing.dxf")
        groups = view_measurements(doc, inspect_components(doc, include_details=True), [])
        totals = {(g["view"]["bounds_xy"][0], g["kind"]): g["selected_view_quantity"]
                  for g in groups}
        self.assertEqual(totals[(1000, "fan_filter_unit")], None)
        self.assertEqual(totals[(1000, "equipment")], 1)
        self.assertEqual(totals[(3000, "fan_filter_unit")], 1)

    def test_rotated_mirrored_scaled_and_base_offset(self):
        for x, angle, scale in ((1840, 180, 2), (1840, 0, -2), (960, 0, 2)):
            with self.subTest(x=x, angle=angle):
                def scene(doc):
                    doc.modelspace().add_blockref("X-91", (x, 250),
                        dxfattribs={"rotation": angle, "xscale": scale})
                self.check(scene)
        def offset(doc):
            doc.blocks.get("X-91").block.dxf.base_point = (100, 0)
            extra(1850)(doc)
        self.check(offset)

    def test_overlapping_view_requires_unique_location(self):
        def scene(doc):
            m = doc.modelspace()
            # Overlap only the right side of the plan. Neither registered symbol
            # nor its frame caption is touched by this second view.
            m.add_lwpolyline([(1580, 0), (1970, 0), (1970, 500), (1580, 500)], close=True)
            text(m, "剖面图", (1880, 400))
            extra(1620)(doc)
        result = self.check(scene)
        self.assertEqual(result["reason"], "plan_symbol_membership_unresolved")
        self.check(scene, True, "cross_view_identity")

    def test_missing_definition_only_invalidates_its_own_known_role(self):
        def scene(doc):
            doc.layers.new("equipment")
            doc.blocks.new("E").add_circle((0, 0), 12)
            for name, x in (("E", 1150), ("UNRESOLVED", 1200)):
                doc.modelspace().add_blockref(name, (x, 300), dxfattribs={"layer": "equipment"})
        folder, _ = self.case(scene)
        doc = ezdxf.readfile(folder / "drawing.dxf")
        groups = view_measurements(doc, inspect_components(doc, include_details=True), [])
        totals = {g["kind"]: g["selected_view_quantity"] for g in groups}
        self.assertIsNone(totals["equipment"])
        self.assertEqual(totals["fan_filter_unit"], 1)
        self.check(scene, True)

    def test_hidden_definition_and_legend_dependencies(self):
        for mode in ("core", "layer", "legend", "legend_border", "legend_heading"):
            with self.subTest(mode=mode):
                def scene(doc):
                    if mode in ("legend_border", "legend_heading"):
                        typ = "TEXT" if mode == "legend_heading" else "LWPOLYLINE"
                        doc.modelspace().query(typ)[0].dxf.invisible = 1
                    else:
                        doc.layers.new("off").off()
                        for primitive in doc.blocks.get("A-18" if mode == "legend" else "X-91"):
                            if mode == "layer":
                                primitive.dxf.layer = "off"
                            else:
                                primitive.dxf.invisible = 1
                self.check(scene)
                self.check(scene, False, "cross_view_identity")

    def test_alias_array_clip_nested_and_outside_view_control(self):
        for mode in ("array", "clip", "nested", "zero_spacing", "renamed_nested"):
            for x in (1250, 3700):
                with self.subTest(mode=mode, x=x):
                    def scene(doc):
                        m = doc.modelspace()
                        if mode in ("nested", "renamed_nested"):
                            name = "A-18"
                            if mode == "renamed_nested":
                                fresh = doc.blocks.new("ALT-COPY")
                                for entity in doc.blocks.get(name):
                                    fresh.add_entity(entity.copy())
                                name = "ALT-COPY"
                            doc.blocks.new("Z").add_blockref(name, (0, 0))
                            m.add_blockref("Z", (x, 130))
                            return
                        item = m.add_blockref("A-18", (x, 130))
                        if mode == "clip":
                            XClip(item).set_block_clipping_path([(-5, -5), (50, 50)])
                        else:
                            item.dxf.column_count = 2
                            item.dxf.column_spacing = 0 if mode == "zero_spacing" else 100
                    self.check(scene, x > 3000)
                    self.check(scene, True, "cross_view_identity")

    def test_second_grid_cell_and_transformed_nested_geometry_can_enter_plan(self):
        def grid(doc):
            item = doc.modelspace().add_blockref("A-18", (860, 130))
            item.dxf.column_count = 2
            item.dxf.column_spacing = 250
        def nested(doc):
            doc.blocks.new("Z").add_blockref("A-18", (0, 200))
            doc.modelspace().add_blockref("Z", (800, 220),
                                         dxfattribs={"rotation": 270, "yscale": 2})
        for scene in (grid, nested):
            self.check(scene)
            self.check(scene, True, "cross_view_identity")

    def test_unrelated_same_name_array_does_not_cancel_identity(self):
        def scene(doc):
            doc.modelspace().add_blockref("X-91", (4000, 150)).dxf.column_count = 2
        self.check(scene, True, "cross_view_identity")
        self.check(scene, True)

    def test_placeholder_strings_are_not_version_or_schedule_evidence(self):
        for value in ("未定", "待确认", "TBC"):
            self.check(lambda doc: None, overrides={n: {"revision": value}
                       for n in ("scope.json", "reference.json")})
            self.check(lambda doc: None, overrides={"reference.json": {"locator": value}})
