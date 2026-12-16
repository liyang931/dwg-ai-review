"""Synthetic adapter and binding tests only. No native drawing or project evidence."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "mcp_server")]
import dwg_evidence as de
import adapter


def record(owner, h, kind, child=None, fields=None, array=False):
    return {"owner": owner, "handle": h, "kind": kind, "child": child, "array": array,
            "layer": "TEST", "fields": fields}


def text():
    return {"text": "测试 01", "xyz": [0, 1, 0], "height": 3.5, "scale": 100}


class TestDwgEvidence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "mock.dwg"
        self.body = b"AC1032test-only"
        self.path.write_bytes(self.body)
        self.sha = sha256(self.body).hexdigest()
        self.raw = {
            "schema": 1, "mode": "native", "sha": self.sha, "notices": 1, "tangentWarnings": 0,
            "declarations": {"TCH_TEXT": 1, "TCH_OPENING": 1},
            "blocks": [{"id": "A", "role": "model", "xref": False},
                       {"id": "B", "role": "definition", "xref": False},
                       {"id": "C", "role": "paper", "xref": False}],
            "records": [record("A", "1", "INSERT", "B"), record("A", "2", "INSERT", "B"),
                        record("B", "3", "TCH_TEXT", fields=text()),
                        record("C", "4", "TCH_OPENING")]}
        self.target = {"source_sha256": self.sha, "owner": "B", "space": "A",
                       "insert_path": ["1"], "handle": "3", "class": "TCH_TEXT"}
        self.request = {"source_sha256": self.sha, "targets": [self.target], "field": "text"}

    def check(self, req=None):
        with patch.object(de, "_reader", return_value=deepcopy(self.raw)):
            r = de.inspect(self.path, req)
        self.assertIs(r["may_count"], False)
        self.assertIs(r["may_decide"], False)
        self.assertEqual((r["screening_status"], r["compliance_status"]), ("UNKNOWN", "UNKNOWN"))
        self.assertNotIn("passed", r)
        return r

    def test_inventory_is_not_text_or_quantity(self):
        r = self.check()
        self.assertEqual(r["located_candidates"], 3)
        self.assertEqual(r["tch_traversed_records"]["TCH_TEXT"], 1)
        self.assertEqual([i["target"]["insert_path"] for i in r["items"]], [["1"], ["2"], []])
        self.assertEqual([i["space_role"] for i in r["items"]], ["model", "model", "paper"])
        self.assertNotIn("测试", json.dumps(r, ensure_ascii=False))

    def test_text_only_as_candidate(self):
        r = self.check(self.request)
        self.assertEqual(r["status"], "CANDIDATES_ONLY")
        self.assertEqual(r["items"][0]["evidence"], text())
        self.assertEqual(r["coordinate_basis"], "owner_local_not_world")

    def test_shared_block_multiple_instances(self):
        r = self.check(dict(self.request, targets=[self.target, dict(self.target, insert_path=["2"])]))
        self.assertEqual([x["status"] for x in r["items"]], ["CANDIDATE", "CANDIDATE"])
        self.assertNotEqual(r["items"][0]["target"], r["items"][1]["target"])

    def test_wrong_path_owner_space_class_or_handle(self):
        for k, v in [("insert_path", []), ("insert_path", ["2","1"]), ("space","C"),
                     ("owner","A"),("class","TCH_MTEXT"), ("handle","9")]:
            with self.subTest(key=k, value=v):
                q = dict(self.request, targets=[{**self.target, k:v}])
                row = self.check(q)["items"][0]
                self.assertEqual(row["reason"], "target_not_located_in_scope")
                self.assertNotIn("evidence", row)

    def test_cross_file_replay_before_reader(self):
        self.path.write_bytes(self.body + b"revision")
        with patch.object(de, "_reader") as reader:
            self.assertEqual(de.inspect(self.path, self.request)["reason"], "source_pin_required_or_changed")
            reader.assert_not_called()

    def test_target_pin_cannot_be_omitted_or_substituted(self):
        for other in ("0"*64, None):
            q = dict(self.request, targets=[dict(self.target,source_sha256=other)])
            self.assertEqual(self.check(q)["reason"], "unbound_target")

    def test_duplicate_and_large_batches(self):
        self.assertEqual(self.check(dict(self.request, targets=[self.target]*2))["reason"], "duplicate_target")
        self.assertEqual(self.check(dict(self.request, targets=[self.target]*25))["reason"], "bad_field_request")

    def test_caller_cannot_add_evidence_or_command(self):
        for q in [dict(self.request, exe="anything"), dict(self.request, targets=[dict(self.target,
                  verified=True)]), dict(self.request, field="approve"), {"request_path":"x"}]:
            with patch.object(de, "_reader") as reader:
                self.assertEqual(de.inspect(self.path,q)["status"], "UNKNOWN")
                reader.assert_not_called()

    def test_incomplete_query_and_invalid_paging(self):
        for q in [dict(self.request, offset=0), {"targets":[]}, {"source_sha256":self.sha,"field":"text"},
                  {"offset":True}, {"offset":1}, {"scope":[]}, {"scope":"all"}, {"offset":-1}]:
            self.assertEqual(self.check(q)["status"], "UNKNOWN")
        self.assertEqual(self.check({"offset":4,"source_sha256":self.sha})["reason"],
                         "inventory_offset_out_of_range")

    def test_pagination_reuses_source_pin(self):
        with patch.object(de, "PAGE", 2):
            page = self.check()
            self.assertEqual(page["next_offset"], 2)
            self.assertEqual(self.check({"source_sha256":self.sha, "offset":2})["items"][0]["space_role"],
                             "paper")

    def test_wrong_reader_binding(self):
        for k,v in (("sha","f"*64), ("mode","ordinary"), ("schema",True)):
            with self.subTest(key=k):
                with patch.dict(self.raw, {k:v}):
                    self.assertEqual(self.check(self.request)["reason"], "reader_source_or_scope_mismatch")

    def test_unknown_mixed_with_candidate(self):
        targets = [i["target"] for i in self.check()["items"]]
        r = self.check(dict(self.request, targets=targets))
        self.assertEqual(r["status"], "UNKNOWN")
        self.assertEqual(r["items"][-1]["reason"], "field_not_supported_for_class")
        self.assertNotIn("evidence", r["items"][-1])

    def test_no_width_or_wall_inference(self):
        for field in ("wall_thickness", "opening_width", "clear_width", "drawing_title"):
            self.assertEqual(self.check(dict(self.request,field=field))["items"][0]["status"], "UNKNOWN")

    def test_disallow_arbitrary_proprietary_text(self):
        self.raw["records"][2]["kind"] = self.target["class"] = "TCH_DRAWINGNAME"
        self.assertEqual(self.check(self.request)["items"][0]["reason"], "field_not_supported_for_class")

    def test_damaged_fields_do_not_release_partial_text(self):
        for key, val in [("text", "\ufffd"), ("text", "X\0Y"), ("text", "X"*4097),
                         ("height", float("nan")), ("height", True), ("scale", 0),
                         ("xyz",[1,2]), ("xyz",[1,2,float("inf")])]:
            with self.subTest(key=key), patch.dict(self.raw["records"][2]["fields"],{key:val}):
                row = self.check(self.request)["items"][0]
                self.assertEqual(row["reason"], "missing_or_invalid_text_fields")
                self.assertNotIn("evidence", row)

    def test_parser_warning_veto(self):
        self.raw["tangentWarnings"] = 1
        r = self.check(self.request)
        self.assertIn("native_decoder_warning_text_withheld", r["limitations"])
        self.assertNotIn("evidence", r["items"][0])

    def test_xref_placements_not_claimed(self):
        self.raw["blocks"][1]["xref"] = True
        r = self.check(self.request)
        self.assertIn("unresolved_or_external_reference", r["limitations"])
        self.assertIn("unplaced_or_unresolved_records", r["limitations"])
        self.assertNotIn("evidence", r["items"][0])

    def test_arrays_not_single_placements(self):
        self.raw["records"][0]["array"] = True
        r = self.check(self.request)
        self.assertIn("array_placement_unresolved", r["limitations"])
        self.assertEqual(r["items"][0]["status"], "UNKNOWN")

    def test_cycle_is_not_expanded_forever(self):
        self.raw["records"].append(record("B","5","INSERT","B"))
        r = self.check()
        self.assertIn("cyclic_reference", r["limitations"])
        self.assertEqual(r["coverage"], "UNVERIFIED")

    def test_ambiguous_duplicate_handle(self):
        self.raw["records"][-1]["handle"] = "3"
        self.assertEqual(self.check()["reason"], "invalid_reader_output")

    def test_incomplete_reader_not_absence(self):
        self.raw["records"].clear()
        r = self.check()
        self.assertIn("class_counts_differ_not_proof_of_absence", r["limitations"])
        self.assertEqual(r["reason"], "no_located_candidates_not_absence")
        self.assertEqual(r["status"], "UNKNOWN")

    def test_header_and_size_before_reader(self):
        with patch.object(de, "MAX_BYTES", 3):
            self.assertEqual(self.check()["reason"], "unsafe_or_oversized_input")
        self.path.write_bytes(b"not-a-dwg")
        self.assertEqual(self.check()["reason"], "invalid_dwg_header")

    def test_unavailable_and_untrusted_runtime(self):
        with patch.object(de, "RUNTIME", self.root):
            self.assertEqual(de.inspect(self.path)["reason"],"reader_not_built")
            (self.root / "build.json").write_text('{"files": {}, "files":{}}')
            self.assertEqual(de.inspect(self.path)["reason"],"reader_integrity_failed")

    def test_binary_change_rejected(self):
        with patch.object(de, "RUNTIME", self.root):
            meta={"acadsharp":de.AC,"csutilities":de.CS,"files":{}}
            for name in de.FILES:
                (self.root/name).write_bytes(b"test")
                meta["files"][name]=sha256(b"test").hexdigest()
            (self.root/"build.json").write_text(json.dumps(meta))
            (self.root/"DwgEvidence.dll").write_bytes(b"changed")
            with patch.object(subprocess,"run") as sub:
                self.assertEqual(de.inspect(self.path)["reason"], "reader_integrity_failed")
                sub.assert_not_called()

    def test_rejected_or_timed_out_child(self):
        with patch.object(de, "RUNTIME", self.root), patch("shutil.which", return_value="fake"):
            meta={"acadsharp":de.AC,"csutilities":de.CS,"files":{}}
            for name in de.FILES:
                (self.root/name).write_bytes(b"test")
                meta["files"][name]=sha256(b"test").hexdigest()
            (self.root/"build.json").write_text(json.dumps(meta))
            with patch.object(subprocess,"run",side_effect=subprocess.TimeoutExpired("cmd",30)):
                self.assertEqual(de.inspect(self.path)["reason"], "reader_timeout")
            with patch.object(subprocess,"run",return_value=subprocess.CompletedProcess("cmd",3,b"")):
                self.assertEqual(de.inspect(self.path)["reason"], "reader_limit")

    def test_adapter_root_and_extension(self):
        with patch.object(adapter, "_LAUNCH_PROJECT_ROOT", self.root):
            for name in ["../mock.dwg", "mock.dxf", str(self.path), "mock.dwg:stream"]:
                self.assertEqual(adapter.inspect_dwg(name)["reason"], "unexpected_input_path")
            with patch.object(de,"_reader",return_value=self.raw):
                self.assertEqual(adapter.inspect_dwg("mock.dwg",self.request),self.check(self.request))

    def test_duplicate_json_cli_input_is_invalid(self):
        p = subprocess.run([sys.executable,"-B",str(ROOT/"scripts/review_cli.py"),"dwg",str(self.path),
                            "--request", "-"], input=b'{"field":1,"field":2}', capture_output=True, timeout=15)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(json.loads(p.stdout)["reason"],"invalid_request_json")


if __name__ == "__main__":
    unittest.main()
