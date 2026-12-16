"""Synthetic drawing/BOQ acceptance: observable behavior, CLI and real stdio."""
import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import ezdxf
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "examples" / "owner_review"))
from make_demo import build, file_sha, save_case
from owner_review import review

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
except ImportError:
    ClientSession = None


class OwnerReview(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name) / "synthetic"
        self.case, self.pin = build(self.root)

    def run_review(self, track="both", pin=True):
        return review(self.root, "case.json", track=track, pin=self.pin if pin is True else pin)

    def by_kind(self, track, kind):
        return [f for f in self.run_review(track)[track]["findings"] if f["kind"] == kind]

    def commit(self):
        # Only a fictitious fixture; this operation is not provided to the production agent.
        self.pin = save_case(self.root, self.case)

    def workbook(self, mutate):
        p = self.root / self.case["boq"]["file"]
        b = load_workbook(p)
        try:
            mutate(b)
            b.save(p)
        finally:
            b.close()
        self.case["boq"]["sha256"] = file_sha(p)
        self.commit()

    def drawing(self, i, mutate):
        d = self.case["drawings"][i]
        p = self.root / d["file"]
        doc = ezdxf.readfile(p)
        mutate(doc)
        doc.saveas(p)
        d["sha256"] = file_sha(p)
        self.commit()

    def test_same_equipment_parameter_cross_discipline(self):
        flag, = self.by_kind("drawing", "CROSS_DRAWING_PARAMETER_DIFFERENCE")
        self.assertEqual((flag["object"], flag["field"], flag["canonical_values"], flag["unit"]),
                         ("AC-02", "input_power", ["37000", "45000"], "W"))
        self.assertEqual({e["drawing"] for e in flag["evidence"]}, {"电施-05", "气施-02"})
        for e in flag["evidence"]:
            self.assertEqual(e["sha256"], file_sha(self.root / e["file"]))
            self.assertEqual((e["floor"], e["axes"]), ("1F", "A–B/1–3"))
            self.assertEqual(ezdxf.readfile(self.root / e["file"]).entitydb[e["handle"]].dxf.text, e["raw"])

    def test_si_prefix_case_is_not_collapsed(self):
        from owner_sources import canonical, InputError
        from decimal import Decimal
        self.assertEqual(canonical("1", "mW")[0], Decimal("0.001"))
        self.assertEqual(canonical("1", "MW")[0], Decimal("1000000"))
        with self.assertRaises(InputError):
            canonical("1", "mw")

    def test_equivalent_units_are_equal(self):
        equal, = self.by_kind("drawing", "DRAWING_PARAMETER_EQUAL")
        self.assertEqual(equal["canonical_values"], ["37000", "37000"])
        self.assertEqual(equal["status"], "MATCHED")

    def test_two_different_airflow_fields_are_never_compared(self):
        rows = self.by_kind("drawing", "PARAMETER_COMPARISON_PENDING")
        self.assertEqual({r["field"] for r in rows}, {"ventilation_flow", "compressed_air_delivery"})
        self.assertTrue(all(r["object"] == "AC-03" for r in rows))

    def test_in_scope_quantity_difference_has_both_locators(self):
        row, = self.by_kind("boq", "BOQ_QUANTITY_DIFFERENCE")
        self.assertEqual((row["object"], row["delta_drawing_minus_boq"]), ("FFU-01", "2"))
        plan, excel = row["evidence"]
        self.assertEqual((excel["sheet"], excel["row"], excel["cells"]["quantity"]), ("装修安装清单", 2, "D2"))
        self.assertEqual(plan["method"], "explicit_dxf_label")
        self.assertEqual(row["basis"], "stated_design_quantity")

    def test_incompatible_units_never_subtracted(self):
        row, = self.by_kind("boq", "BOQ_UNIT_DIMENSION_DIFFERENCE")
        self.assertEqual((row["drawing_unit"], row["boq_unit"]), ("m", "㎡"))
        self.assertNotIn("delta_drawing_minus_boq", row)

    def test_two_extraction_methods_original_handle_or_explicit_label(self):
        rows = {r["object"]: r for r in self.by_kind("boq", "BOQ_QUANTITY_EQUAL")}
        f = rows["FAN-PHYSICAL"]
        self.assertEqual(f["basis"], "unique_plan_equipment")
        self.assertEqual([e["raw"]["instance"] for e in f["evidence"][:-1]], ["SF-101", "SF-102"])
        self.assertEqual(rows["FLOOR-EDGE"]["boq_quantity"], "3.000")

    def test_closed_scope_omission_but_inclusion_pending(self):
        row, = self.by_kind("boq", "REQUIRED_SEPARATE_BOQ_LINE_MISSING")
        self.assertEqual(row["object"], "CLEAN-LIFT")
        self.assertEqual(row["evidence"][-1]["method"], "all_supported_rows_exact_scope_and_object")
        pending, = self.by_kind("boq", "NO_DIRECT_BOQ_ROW_PENDING")
        self.assertEqual(pending["object"], "FAN-CAB")
        self.assertTrue(any(e.get("object") == "ELECTRICAL-BUNDLE" for e in pending["evidence"]))

    def test_duplicate_identical_full_work_vs_split_pending(self):
        row, = self.by_kind("boq", "DUPLICATE_FULL_BOQ_LINE")
        self.assertEqual((row["no_sum"], row["object"]), (True, "AIRLOCK"))
        self.assertTrue({4, 5}.issubset({e.get("row") for e in row["evidence"]}))
        pending, = self.by_kind("boq", "MULTIPLE_ROWS_OR_INCLUDED_WORK")
        self.assertEqual(pending["object"], "AIR-COVER")

    def test_feature_and_scope_issues_do_not_publish_quantity_delta(self):
        a, = self.by_kind("boq", "BOQ_FEATURE_SPEC_DIFFERENCE")
        b, = self.by_kind("boq", "SUPPLY_INSTALL_SCOPE_DIFFERENCE")
        self.assertEqual(a["approved_spec"], "规格=SIDE-50")
        self.assertEqual(b["approved_scope"], "install_only")
        self.assertNotIn("delta_drawing_minus_boq", a)
        self.assertNotIn("delta_drawing_minus_boq", b)

    def test_native_header_is_not_native_measurement(self):
        pending, = self.by_kind("boq", "DRAWING_QUANTITY_SOURCE_PENDING")
        self.assertEqual(pending["reasons"], ["native_dwg_semantics_pending"])
        self.assertTrue(any(r["object"] == "FFU-02" and r["status"] == "PENDING"
                            for r in self.run_review()["boq"]["findings"]))

    def test_with_no_independent_pin_only_pending(self):
        r = self.run_review(pin=None)
        self.assertFalse(r["independently_pinned"])
        self.assertTrue(all(a["status"] == "PENDING" for t in ("drawing", "boq")
                            for a in r[t]["findings"]))

    def test_wrong_pin_stops_before_project_data_read(self):
        r = self.run_review(pin="0" * 64)
        self.assertEqual(r["intake_error"], "case_pin_mismatch")
        self.assertFalse(any(f["evidence"] for t in ("drawing", "boq") for f in r[t]["findings"]))

    def test_scope_file_outside_root_is_not_read(self):
        with tempfile.TemporaryDirectory() as outside:
            path = Path(outside) / "source.dxf"
            path.write_bytes(b"external-only")
            link = self.root / "linked.dxf"
            try:
                link.symlink_to(path)
            except (OSError, NotImplementedError):
                self.skipTest("symbolic links unavailable")
            self.case["drawings"][0].update(file="linked.dxf", sha256=file_sha(path))
            self.commit()
            messages = self.by_kind("drawing", "DRAWING_PARAMETER_SOURCE_PENDING")
            self.assertIn("input_outside_project", messages[0]["reasons"])

    def test_drawing_only_and_boq_only_are_separate(self):
        self.assertEqual(self.run_review("drawing")["boq"]["status"], "NOT_RUN")
        self.assertEqual(self.run_review("boq")["drawing"]["status"], "NOT_RUN")
        self.case["boq"] = None
        self.commit()
        self.assertEqual(self.run_review("drawing")["drawing"]["counts"]["CONFIRMED"], 1)

    def test_workbook_wrong_issuance_blocks_only_boq(self):
        self.case["boq"]["issue"] = "DEMO-2026-R2"
        self.commit()
        r = self.run_review()
        self.assertEqual(r["drawing"]["counts"]["CONFIRMED"], 1)
        self.assertEqual(r["boq"]["counts"]["CONFIRMED"], 0)
        self.assertEqual(r["boq"]["findings"][0]["kind"], "BOQ_ISSUE_NOT_SAME")

    def test_workbook_changed_bytes_freeze_boq(self):
        p = self.root / "existing-boq.xlsx"
        with p.open("ab") as f:
            f.write(b"synthetic change")
        r = self.run_review()
        self.assertEqual(r["boq"]["counts"]["CONFIRMED"], 0)
        self.assertIn("boq_hash_mismatch", r["boq"]["findings"][0]["reasons"])

    def test_scope_floor_disagreement_never_cross_matches(self):
        self.case["drawings"][1]["floor"] = "2F"
        self.commit()
        self.assertEqual(self.run_review("drawing")["drawing"]["counts"]["CONFIRMED"], 0)
        self.assertTrue(any("scope_floor_axes_inconsistent" in r.get("reasons", [])
                            for r in self.run_review("drawing")["drawing"]["findings"]))

    def test_duplicate_same_source_under_new_name_rejected(self):
        self.case["drawings"][1]["sha256"] = self.case["drawings"][0]["sha256"]
        self.commit()
        self.assertEqual(self.run_review()["intake_error"], "same_drawing_reused_in_package")

    def test_hidden_rows_disallow_closed_scope_claims(self):
        self.workbook(lambda b: setattr(b.active.row_dimensions[2], "hidden", True))
        r = self.run_review()["boq"]
        self.assertEqual(r["counts"]["CONFIRMED"], 0)
        self.assertIn("hidden_boq_row_pending", r["findings"][0]["reasons"])

    def test_unadmitted_sheet_disallows_missing(self):
        def add(b):
            b.create_sheet("待审补遗").sheet_state = "hidden"
        self.workbook(add)
        self.assertEqual(self.run_review()["boq"]["counts"]["CONFIRMED"], 0)
        self.assertIn("workbook_has_unadmitted_sheets", self.run_review()["boq"]["findings"][0]["reasons"])

    def test_formula_never_evaluated_or_treated_as_zero(self):
        self.workbook(lambda b: b.active.__setitem__("D2", "=10"))
        r = self.run_review()["boq"]
        self.assertEqual(r["counts"]["CONFIRMED"], 0)
        self.assertIn("formula_or_error_cell_pending", r["findings"][0]["reasons"])

    def test_unrecognized_geometry_scope_not_used_as_absence(self):
        def add_xref(d):
            d.add_xref_def("revision-missing.dwg", name="SYNTHETIC_XREF")
            d.modelspace().add_blockref("SYNTHETIC_XREF", (0, 0))
        self.drawing(2, add_xref)
        r = self.run_review()["boq"]
        self.assertEqual(r["counts"]["CONFIRMED"], 0)
        self.assertTrue(any("drawing_has_xref_dependency" in f.get("reasons", []) for f in r["findings"]))

    def test_repeated_physical_instance_blocks_recounting(self):
        def add_repeat(d):
            a = d.modelspace().add_blockref("DEMO-EQUIPMENT", (5300, 800),
                                            dxfattribs={"layer": "OWNER-AUDIT"})
            a.add_attrib("AUDIT_ITEM", "FAN-PHYSICAL", insert=(5300, 800))
            a.add_attrib("AUDIT_INSTANCE", "SF-101", insert=(5300, 800))
        self.drawing(2, add_repeat)
        r = self.run_review()["boq"]
        self.assertEqual(r["counts"]["CONFIRMED"], 0)
        self.assertTrue(any("same_equipment_instance_repeated" in f.get("reasons", [])
                            for f in r["findings"]))

    def test_no_closed_world_declaration_means_no_definite_omission_or_duplicate(self):
        self.case["boq"]["complete_scopes"] = []
        self.commit()
        codes = {r["kind"] for r in self.run_review()["boq"]["findings"] if r["status"] == "CONFIRMED"}
        self.assertNotIn("REQUIRED_SEPARATE_BOQ_LINE_MISSING", codes)
        self.assertNotIn("DUPLICATE_FULL_BOQ_LINE", codes)
        self.assertIn("BOQ_QUANTITY_DIFFERENCE", codes)

    def test_missing_contract_scope_is_pending(self):
        self.case["scope_rules"] = [r for r in self.case["scope_rules"] if r["object"] != "CLEAN-LIFT"]
        self.commit()
        r = self.run_review()["boq"]
        self.assertTrue(any(f["object"] == "CLEAN-LIFT" and f["status"] == "PENDING" for f in r["findings"]))

    @unittest.skipUnless(ClientSession is not None, "stdio dependency unavailable")
    def test_actual_stdio_cli_three_tracks_json_equivalence(self):
        async def compare():
            server = StdioServerParameters(
                command=sys.executable, args=[str(ROOT / "mcp_server/server.py"),
                                              "--project-root", str(self.root),
                                              "--owner-review-pin", self.pin],
                cwd=str(ROOT))
            async with stdio_client(server) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    listed = await session.list_tools()
                    chosen, = [t for t in listed.tools if t.name == "review_owner_package"]
                    self.assertTrue(chosen.annotations.readOnlyHint)
                    self.assertNotIn("pin", chosen.inputSchema.get("properties", {}))
                    for track in ("drawing", "boq", "both"):
                        with self.subTest(track=track):
                            response = await session.call_tool("review_owner_package",
                                                               {"case": "case.json", "track": track})
                            expected = subprocess.check_output(
                                [sys.executable, str(ROOT / "scripts/review_cli.py"), "owner",
                                 "--project-root", str(self.root), "--track", track,
                                 "--pin", self.pin, "case.json"], cwd=ROOT, text=True, encoding="utf-8")
                            self.assertFalse(response.isError)
                            self.assertEqual(response.structuredContent, json.loads(expected))
        asyncio.run(compare())

    @unittest.skipUnless(ClientSession is not None, "stdio dependency unavailable")
    def test_real_stdio_without_operator_pin_and_outside_root(self):
        async def check():
            server = StdioServerParameters(command=sys.executable, args=[
                str(ROOT / "mcp_server/server.py"), "--project-root", str(self.root)], cwd=str(ROOT))
            async with stdio_client(server) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    a = (await session.call_tool("review_owner_package", {"case": "case.json"})).structuredContent
                    self.assertEqual((a["drawing"]["counts"]["CONFIRMED"], a["boq"]["counts"]["CONFIRMED"]), (0, 0))
                    b = (await session.call_tool("review_owner_package", {"case": "../case.json"})).structuredContent
                    self.assertEqual(b["screening_status"], "UNKNOWN")
        asyncio.run(check())


if __name__ == "__main__":
    unittest.main()
