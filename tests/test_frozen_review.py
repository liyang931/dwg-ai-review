"""End-to-end CLI and independent acceptance tests using invented DXF objects."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import ezdxf

from synthetic_agent_case import make_case
from convert_dwg import file_sha256
from review_agent import run
from review_gate import accept
from review_snapshot import Gap, case_pin

CLI = Path(__file__).resolve().parents[1] / "scripts" / "review_cli.py"


class FrozenReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.case = self.folder / "case"
        self.case.mkdir()
        self.pin = make_case(self.case)
        self.report = self.folder / "report.json"
        self.dxf = self.case / "drawing.dxf"
        self.scope = self.case / "scope.json"
        self.ref = self.case / "reference.json"

    def cli(self, *args, code=2, root=None):
        proc = subprocess.run([sys.executable, CLI, root or self.case, *args],
                              env={**os.environ, "PYTHONUTF8": "1"}, capture_output=True,
                              encoding="utf-8", timeout=45)
        self.assertEqual(proc.returncode, code, proc.stderr or proc.stdout)
        result = json.loads(proc.stdout)
        self.assertEqual(result["compliance_status"], "UNKNOWN")
        if code == 2:
            self.assertNotIn("candidate", result)
            self.assertIn(result["status"], ("UNKNOWN", "NEEDS_ACTION"))
        return result

    def update(self, path, **values):
        data = json.loads(path.read_bytes())
        data.update(values)
        path.write_text(json.dumps(data), encoding="utf-8")

    def redraw(self, doc):
        # Simulate an independently issued *new* case, never use its pin to
        # authenticate a prior report.
        doc.saveas(self.dxf)
        for path in (self.scope, self.ref):
            self.update(path, drawing_sha256=file_sha256(self.dxf))

    def unknown(self, reason):
        result = run(self.case, case_pin(self.case))
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["reason"], reason)
        self.assertNotIn("candidate", result)
        return result

    def test_cli_freeze_save_replay_does_not_read_live_original(self):
        frozen = self.folder / "frozen"
        receipt = self.cli("--freeze", frozen, code=0)
        self.assertEqual(receipt["pin"], self.pin)
        self.ref.unlink()
        result = self.cli("--pin", self.pin, "--save", self.report, root=frozen, code=0)
        self.assertEqual(result["controller"], "local_policy")
        self.assertEqual(result["actions"], ["inspect_views", "measure_plan", "submit"])
        self.assertEqual(result["status"], "CANDIDATE_VERIFIED")
        candidate = result["candidate"]
        self.assertEqual((candidate["quantity"], candidate["unit"]), (1, "台"))
        self.assertIsNone(candidate["design_total"])
        self.assertIsNone(candidate["site_actual_quantity"])
        evidence = candidate["evidence"][0]
        self.assertEqual(evidence["plan"]["view"]["kind"], "plan")
        self.assertEqual(evidence["other"]["view"]["kind"], "section")
        self.assertNotEqual(evidence["plan"]["instance_tag_handle"],
                            evidence["other"]["instance_tag_handle"])
        self.assertEqual(self.cli("--pin", self.pin, "--replay", self.report,
                                  root=frozen, code=0), result)

    def test_cli_requires_external_pin_and_never_overwrites(self):
        self.assertEqual(self.cli()["reason"], "external_pin_required")
        self.report.write_text("preserve", encoding="utf-8")
        self.cli("--pin", self.pin, "--save", self.report)
        self.assertEqual(self.report.read_text(encoding="utf-8"), "preserve")
        self.cli("--freeze", self.case)
        self.assertEqual(case_pin(self.case), self.pin)

    def test_cli_report_replacement_and_source_removal(self):
        result = self.cli("--pin", self.pin, "--save", self.report, code=0)
        result["candidate"]["quantity"] = 2
        self.report.write_text(json.dumps(result), encoding="utf-8")
        stale = self.cli("--pin", self.pin, "--replay", self.report)
        self.assertEqual(stale["reason"], "saved_report_differs_from_recalculation")
        self.ref.unlink()
        self.assertEqual(self.cli("--pin", self.pin)["reason"], "reference_unavailable")

    def test_cli_replacing_source_and_its_claimed_hash_does_not_repin(self):
        self.dxf.write_bytes(self.dxf.read_bytes() + b"\n")
        for path in (self.scope, self.ref):
            self.update(path, drawing_sha256=file_sha256(self.dxf))
        self.assertEqual(self.cli("--pin", self.pin)["reason"], "snapshot_pin_mismatch")

    def test_every_file_is_bound_even_when_only_whitespace_changes(self):
        for path in (self.scope, self.dxf, self.ref):
            data = path.read_bytes()
            path.write_bytes(data + b" ")
            self.assertEqual(run(self.case, self.pin)["reason"], "snapshot_pin_mismatch")
            path.write_bytes(data)

    def test_cli_identity_goal_expands_once_instead_of_measuring(self):
        root = self.folder / "crowded"
        root.mkdir()
        pin = make_case(root, crowded=True, goal="cross_view_identity")
        step = self.cli("--pin", pin, "--actions", "inspect_views", root=root)
        self.assertEqual(step["available_actions"], ["expand_views", "stop"])
        self.assertEqual(step["trace"][0]["unresolved_tags"], ["FFU-15"])
        result = self.cli("--pin", pin, root=root, code=0)
        self.assertEqual(result["actions"], ["inspect_views", "expand_views", "submit"])
        self.assertNotIn("quantity", result["candidate"])

    def test_host_may_choose_measurement_first_or_stop(self):
        state = run(self.case, self.pin, [])
        self.assertEqual(state["status"], "NEEDS_ACTION")
        self.assertIn("measure_plan", state["available_actions"])
        prefix = ["measure_plan"]
        self.assertEqual(run(self.case, self.pin, prefix)["available_actions"],
                         ["inspect_views", "stop"])
        self.assertEqual(run(self.case, self.pin, prefix + ["stop"])["status"], "UNKNOWN")
        done = run(self.case, self.pin, prefix + ["inspect_views", "submit"])
        self.assertEqual(done["controller"], "host")
        self.assertEqual(done["candidate"], run(self.case, self.pin)["candidate"])

    def test_early_submit_duplicate_tools_and_action_injection_fail_closed(self):
        for actions in (["submit"], ["expand_views"], ["inspect_views"] * 2,
                        ["inspect_views", "expand_views"], ["run_shell"], ["stop"] * 5,
                        ["inspect_views", "measure_plan", "submit", "stop"]):
            with self.subTest(actions=actions):
                result = run(self.case, self.pin, actions)
                self.assertEqual(result["status"], "UNKNOWN")
                self.assertNotIn("candidate", result)

    def test_incomplete_pair_requests_at_most_one_full_read(self):
        doc = ezdxf.readfile(self.dxf)
        doc.modelspace().query('INSERT[name=="X-91"]')[1].delete_attrib("equipment_id")
        self.redraw(doc)
        result = self.unknown("cross_view_pair_unresolved_after_full_read")
        self.assertEqual(result["actions"], ["inspect_views", "expand_views"])
        self.assertEqual(result["trace"][-1]["unresolved_tags"], ["FFU-15"])

    def test_unplaced_third_symbol_with_same_tag_cannot_hide(self):
        doc = ezdxf.readfile(self.dxf)
        item = doc.modelspace().add_blockref("X-91", (4500, 150))
        item.add_attrib("asset_id", "FFU-15", (4500, 150))
        self.redraw(doc)
        self.unknown("tag_missing_ambiguous_or_reference_disagrees")

    def test_additional_plan_member_is_not_an_approved_subtotal(self):
        doc = ezdxf.readfile(self.dxf)
        doc.modelspace().add_blockref("X-91", (1150, 150))
        self.redraw(doc)
        self.unknown("plan_measurement_incomplete_or_ambiguous")

    def test_scope_readability_and_units_gate(self):
        self.update(self.scope, source_status="tianzheng_unread")
        self.unknown("native_or_tianzheng_readability_unconfirmed")
        self.update(self.scope, source_status="native_checked")
        doc = ezdxf.readfile(self.dxf)
        doc.units = 0
        self.redraw(doc)
        self.unknown("check_units_xrefs_proxies_or_empty_model")

    def test_synthetic_unknown_tch_entity_overrides_readability_declaration(self):
        # Exercise an opaque entity marker, not a native Tianzheng decoder.
        text = self.dxf.read_text(encoding="utf-8")
        self.assertIn("\nTEXT\n", text)
        self.dxf.write_text(text.replace("\nTEXT\n", "\nTCH_WALL\n", 1), encoding="utf-8")
        for path in (self.scope, self.ref):
            self.update(path, drawing_sha256=file_sha256(self.dxf))
        result = self.unknown("unsupported_proprietary_entities")
        self.assertEqual(result["actions"], [])

    def test_two_independent_pairs_match_by_tag_not_row_order(self):
        doc = ezdxf.readfile(self.dxf)
        symbols = []
        for x in (1150, 2150):
            block = doc.modelspace().add_blockref("X-91", (x, 150))
            block.add_attrib("equipment_id", "FFU-16", (x, 150))
            symbols.append(block.dxf.handle)
        self.redraw(doc)
        self.update(self.scope, tags=["FFU-15", "FFU-16"])
        items = json.loads(self.ref.read_bytes())["items"]
        items.insert(0, {"tag": "FFU-16", "plan_handle": symbols[0], "other_handle": symbols[1]})
        self.update(self.ref, items=items)
        candidate = run(self.case, case_pin(self.case))["candidate"]
        self.assertEqual(candidate["quantity"], 2)
        self.assertEqual([item["tag"] for item in candidate["items"]], ["FFU-15", "FFU-16"])

    def test_independent_reference_is_mandatory_and_versioned(self):
        base = self.ref.read_bytes()
        for change, reason in (({"revision": "B"}, "reference_version_or_scope_mismatch"),
                               ({"rule": "different"}, "reference_version_or_scope_mismatch"),
                               ({"locator": ""}, "reference_incomplete"),
                               ({"items": []}, "reference_coverage_mismatch"),
                               ({"items": json.loads(base)["items"] * 2}, "reference_coverage_mismatch")):
            self.ref.write_bytes(base)
            self.update(self.ref, **change)
            self.unknown(reason)

    def test_placeholder_version_and_reference_are_not_evidence(self):
        self.update(self.ref, locator="待核")
        self.unknown("reference_incomplete")
        self.update(self.ref, locator="synthetic schedule!A3", revision="unknown")
        self.update(self.scope, revision="unknown")
        self.unknown("unsupported_goal_or_scope")

    def test_hidden_symbol_or_identifier_does_not_support_a_count(self):
        original = self.dxf.read_bytes()
        for part in ("symbol", "attribute", "layer"):
            self.dxf.write_bytes(original)
            doc = ezdxf.readfile(self.dxf)
            plan = doc.modelspace().query('INSERT[name=="X-91"]')[0]
            if part == "symbol":
                plan.dxf.invisible = 1
            elif part == "attribute":
                plan.attribs[0].is_invisible = True
            else:
                doc.layers.get("0").off()
            self.redraw(doc)
            self.unknown("hidden_evidence")

    def test_nested_same_tag_and_zero_spacing_array_do_not_count(self):
        doc = ezdxf.readfile(self.dxf)
        plan = doc.modelspace().query('INSERT[name=="X-91"]')[0]
        plan.dxf.column_count = 2
        self.redraw(doc)
        self.unknown("unsupported_nested_array_or_clipped_symbol")
        plan.dxf.column_count = 1
        block = doc.blocks.new("assembly")
        nested = block.add_blockref("X-91", (0, 0))
        nested.add_attrib("asset_id", "FFU-15", (0, 0))
        doc.modelspace().add_blockref("assembly", (1600, 180))
        self.redraw(doc)
        self.unknown("unsupported_nested_array_or_clipped_symbol")

    def test_binary_input_and_invalid_dxf(self):
        doc = ezdxf.readfile(self.dxf)
        doc.saveas(self.dxf, fmt="bin")
        for path in (self.scope, self.ref):
            self.update(path, drawing_sha256=file_sha256(self.dxf))
        self.assertEqual(run(self.case, case_pin(self.case))["candidate"]["quantity"], 1)
        self.dxf.write_bytes(b"not a DXF")
        for path in (self.scope, self.ref):
            self.update(path, drawing_sha256=file_sha256(self.dxf))
        self.unknown("unreadable_case_or_report")

    def test_reused_wrong_or_swapped_handles_fail_even_under_new_pin(self):
        item = json.loads(self.ref.read_bytes())["items"][0]
        self.update(self.ref, items=[{**item, "plan_handle": item["other_handle"]}])
        self.unknown("invalid_or_reused_reference_handle")
        self.update(self.ref, items=[{**item, "other_handle": "BEEF"}])
        self.unknown("tag_missing_ambiguous_or_reference_disagrees")
        self.update(self.ref, items=[{**item, "plan_handle": item["other_handle"],
                                      "other_handle": item["plan_handle"]}])
        self.unknown("view_or_identity_unconfirmed")

    def test_gate_does_not_trust_tool_result_or_self_approval(self):
        with patch("review_agent._measure", return_value={"quantity": 2.0, "unit": "台"}):
            self.unknown("proposal_disagrees_with_recalculation")
        items = json.loads(self.ref.read_bytes())["items"]
        for proposal in ({"items": items, "quantity": True, "unit": "台"},
                         {"items": items, "quantity": 1.0, "unit": "台", "approved": True}):
            with self.assertRaisesRegex(Gap, "proposal_disagrees"):
                accept(self.case, self.pin, proposal)

    def test_reference_changed_between_selection_and_submit(self):
        def replace(root, pin, proposal):
            self.update(self.ref, locator="other source")
            return accept(root, pin, proposal)

        with patch("review_agent.accept", side_effect=replace):
            self.unknown("snapshot_pin_mismatch")

    def test_invalid_input_never_resolves_an_empty_plan(self):
        self.update(self.scope, tags=[])
        self.unknown("invalid_or_duplicate_target_tags")
        self.scope.write_text('{"tags":[],"tags":["FFU-15"]}', encoding="utf-8")
        self.unknown("duplicate_json_key")

    def test_case_member_may_not_be_a_link_even_to_identical_bytes(self):
        target = self.folder / "other.json"
        self.ref.rename(target)
        try:
            self.ref.symlink_to(target)
        except OSError:
            self.skipTest("symlinks unavailable")
        self.assertEqual(run(self.case, self.pin)["reason"], "unsafe_or_oversized_input")
