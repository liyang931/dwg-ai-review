"""Mixed readable DXF / opaque input regression, using synthetic fixtures only."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import ezdxf

BASE = Path(os.getenv("OWNER_REVIEW_BASE", Path(__file__).resolve().parents[1]))
sys.path[:0] = [str(BASE / "scripts"), str(BASE / "examples" / "owner_review")]
from make_demo import build, _dxf, file_sha, save_case
from owner_review import review


class MixedDrawing(unittest.TestCase):
    def check_mixed(self, mode):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "synthetic"
            case, _ = build(root)
            affected = case["drawings"][-1]
            affected["file"] = "D-MIXED.dxf"
            source = root / affected["file"]
            _dxf(source, ("FFU-02 | 设计数量=1 台", "CLEAN-LIFT-02 | 设计数量=1 台"))
            case["scope_rules"].append({**case["scope_rules"][0],
                "scope": affected["scope"], "object": "CLEAN-LIFT-02"})
            affected["sha256"] = file_sha(source)

            def run():
                return review(root, "case.json", pin=save_case(root, case))["boq"]["findings"]

            def pick(rows, obj):
                return next(row for row in rows if row["object"] == obj)

            clean = run()
            self.assertEqual(pick(clean, "CLEAN-LIFT-02")["kind"], "REQUIRED_SEPARATE_BOQ_LINE_MISSING")
            self.assertEqual(pick(clean, "FFU-02")["status"], "MATCHED")
            doc = ezdxf.readfile(source)
            if mode == "proxy":
                marker = doc.modelspace().add_point((1, 1), dxfattribs={"layer": "OWNER-AUDIT"})
                doc.saveas(source)
                data = source.read_bytes()
                token = f"  0\nPOINT\n  5\n{marker.dxf.handle}\n".encode()
                self.assertEqual(data.count(token), 1)
                source.write_bytes(data.replace(token, token.replace(b"POINT", b"TCH_SYNTHETIC")))
                self.assertEqual(ezdxf.readfile(source).entitydb[marker.dxf.handle].dxftype(), "TCH_SYNTHETIC")
                reason = "opaque_entities_not_resolved"
            else:
                doc.add_xref_def("missing-external.dxf", "SYNTHETIC-XREF")
                if mode == "xref-insert":
                    doc.modelspace().add_blockref("SYNTHETIC-XREF", (0, 0),
                                                 dxfattribs={"layer": "OWNER-AUDIT"})
                if mode == "xref-nested":
                    block = doc.blocks.new(name="DEMO-NESTED")
                    block.add_blockref("SYNTHETIC-XREF", (0, 0))
                    doc.modelspace().add_blockref("DEMO-NESTED", (0, 0))
                doc.saveas(source)
                reason = "drawing_has_xref_dependency"
            affected["sha256"] = file_sha(source)
            mixed = run()
            self.assertEqual(pick(mixed, "CLEAN-LIFT")["kind"], "REQUIRED_SEPARATE_BOQ_LINE_MISSING")
            self.assertEqual(pick(mixed, "FFU-01")["delta_drawing_minus_boq"], "2")
            pending = [r for r in mixed if r["scope"] == affected["scope"] and r["object"] is None]
            if mode == "xref-unused":
                self.assertEqual(pick(mixed, "CLEAN-LIFT-02")["kind"],
                                 "REQUIRED_SEPARATE_BOQ_LINE_MISSING", pending)
                self.assertEqual(pick(mixed, "FFU-02")["status"], "MATCHED")
            else:
                self.assertTrue(any(reason in r.get("reasons", []) for r in pending), pending)
                for obj in ["CLEAN-LIFT-02", "FFU-02"]:
                    finding = pick(mixed, obj)
                    self.assertEqual(finding["status"], "PENDING")
                    self.assertNotIn("delta_drawing_minus_boq", finding)
                    self.assertNotEqual(finding["kind"], "REQUIRED_SEPARATE_BOQ_LINE_MISSING")

    def test_opaque_custom_entity(self):
        self.check_mixed("proxy")

    def test_inserted_unresolved_xref(self):
        self.check_mixed("xref-insert")

    def test_unused_xref_does_not_taint_review(self):
        self.check_mixed("xref-unused")

    def test_nested_xref_is_a_live_dependency(self):
        self.check_mixed("xref-nested")


if __name__ == "__main__":
    unittest.main(verbosity=2)
