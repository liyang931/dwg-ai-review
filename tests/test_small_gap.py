"""Independent WCS locations and one-edit control fixtures. No GB labels."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import ezdxf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "benchmarks"))
from run_synthetic import create_case

# These identities are fixed before the drawing is read; no checker output,
# calculated width or generated handle is used to construct the register.
DOOR = {"id": "D01", "kind": "door", "center_mm": [1250, 0], "axis_deg": 0}
JOINT = {"id": "J02", "kind": "not_door", "center_mm": [1250, 5000], "axis_deg": 0}


def fixture(root):
    case = next(c for c in json.loads((ROOT / "benchmarks/synthetic_cases.json").read_bytes())
                if c["id"] == "door_small_unmarked")
    path = root / "small.dxf"
    create_case(case, path)
    return path


def register(path, items, **overrides):
    reference = {"format": "small-gap-v1", "sheet": "A01-1F", "revision": "R1",
                 "source": "SYNTHETIC-A01/independent-key-01", "wall_layer": "WALL",
                 "drawing_sha256": sha256(path.read_bytes()).hexdigest(),
                 "items": items, **overrides}
    raw = json.dumps(reference, ensure_ascii=False).encode()
    path.with_suffix(".json").write_bytes(raw)
    return sha256(raw).hexdigest()


def pair(doc, y, gap=900):
    for a, b in ((0, 1000), (1000 + gap, 3000 + gap)):
        doc.modelspace().add_line((a, y), (b, y), dxfattribs={"layer": "WALL"})


class TestSmallGap(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = fixture(Path(tmp.name))
        self.doc = ezdxf.readfile(self.path)

    def check(self, state, items=None, pin=None, **overrides):
        cmd = [sys.executable, str(ROOT / "scripts/check_clear_width.py"),
               str(self.path), "--min-width", "900", "--json"]
        if items is not None:
            pin = register(self.path, items, **overrides)
        if pin is not None:
            cmd += ["--small-gap-register", str(self.path.with_suffix(".json")),
                    "--small-gap-pin", pin]
        before = self.path.read_bytes()
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=35)
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(p.returncode, {"UNKNOWN": 2, "FLAG": 1, "NO_FLAG": 0}[state], p.stderr)
        data = json.loads(p.stdout)
        self.assertEqual(data["screening_status"], state)
        self.assertEqual(data["compliance_status"], "UNKNOWN")
        self.assertIs(data["passed"], {"UNKNOWN": None, "FLAG": False, "NO_FLAG": True}[state])
        return data

    def test_historical_gap_no_labels_cannot_be_assumed_door(self):
        data = self.check("UNKNOWN")
        self.assertEqual(data["doors"], [])
        pending, = data["small_gap_review"]["unresolved"]
        self.assertEqual(pending["midpoint"], [1250, 0])
        self.assertEqual(pending["measured_mm"], 500)
        self.assertEqual(len(pending["source_segments"]), 2)

    def test_normal_candidate_cannot_mask_unregistered_gap(self):
        pair(self.doc, 5000)
        self.doc.saveas(self.path)
        data = self.check("UNKNOWN")
        self.assertEqual([d["measured_mm"] for d in data["doors"]], [900])
        self.assertEqual(data["small_gap_review"]["status"], "REVIEW_REQUIRED")
        # An independently known non-door joint does not create a door alarm.
        data = self.check("NO_FLAG", [{**DOOR, "kind": "not_door"}])
        self.assertEqual(len(data["doors"]), 1)

    def test_existing_alert_is_not_lost_when_another_gap_is_pending(self):
        pair(self.doc, 5000, 850)
        self.doc.saveas(self.path)
        data = self.check("FLAG")
        self.assertEqual(len(data["small_gap_review"]["unresolved"]), 1)
        self.assertEqual([d["measured_mm"] for d in data["doors"]], [850])

    def test_historical_same_bytes_unique_reference(self):
        data = self.check("FLAG", [DOOR])
        self.assertEqual(data["small_gap_review"]["status"], "REGISTER_MATCHED")
        door, = data["doors"]
        self.assertEqual((door["reference_id"], door["measured_mm"]), ("D01", 500))
        self.assertIsNone(door["nominal_mm"])
        self.assertEqual(door["candidate_basis"], "small_gap_with_independent_register")

    def test_identical_geometry_different_semantics(self):
        pair(self.doc, 5000, 500)
        self.doc.saveas(self.path)
        data = self.check("FLAG", [JOINT, DOOR])
        self.assertEqual(len(data["doors"]), 1)
        self.assertEqual(data["doors"][0]["midpoint"], [1250, 0])
        self.assertEqual(len(data["small_gap_review"]["matched"]), 2)
        data = self.check("FLAG", [DOOR])
        self.assertEqual(len(data["small_gap_review"]["extra"]), 1)
        self.assertEqual(data["small_gap_review"]["status"], "REVIEW_REQUIRED")

    def test_removed_one_edge_with_original_key(self):
        original = self.path.read_bytes()
        old_pin = register(self.path, [DOOR])
        self.doc.modelspace().delete_entity(list(self.doc.modelspace())[1])
        self.doc.saveas(self.path)
        self.assertNotEqual(original, self.path.read_bytes())
        self.assertIn("drawing_hash_mismatch", self.check("UNKNOWN", pin=old_pin)["reasons"])
        # A separate synthetic revision reuses independent positions, not detections.
        data = self.check("UNKNOWN", [DOOR], revision="R2")
        self.assertEqual(data["small_gap_review"]["missing"], ["D01"])
        self.assertEqual(data["doors"], [])

    def test_bad_pin_missing_or_placeholder_and_wrong_scope(self):
        pin = register(self.path, [DOOR])
        p = self.path.with_suffix(".json")
        p.write_bytes(p.read_bytes() + b" ")
        self.assertIn("register_pin_mismatch", self.check("UNKNOWN", pin=pin)["reasons"])
        for overrides in ({"revision": "待确认"}, {"source": "UNKNOWN"}, {"wall_layer": "OTHER"}):
            with self.subTest(overrides=overrides):
                self.assertTrue(self.check("UNKNOWN", [DOOR], **overrides)["reasons"])

    def test_coincident_references_or_walls_must_not_pair_by_order(self):
        data = self.check("UNKNOWN", [DOOR, {**DOOR, "id": "D02"}])
        self.assertEqual(len(data["small_gap_review"]["unresolved"]), 1)
        self.assertEqual(data["small_gap_review"]["matched"], [])
        self.doc.modelspace().add_line((0, 0), (1000, 0), dxfattribs={"layer": "WALL"})
        self.doc.saveas(self.path)
        data = self.check("UNKNOWN", [DOOR])
        self.assertEqual(len(data["small_gap_review"]["unresolved"]), 2)
        self.assertEqual(data["small_gap_review"]["matched"], [])

    def test_wrong_axis_and_pending_do_not_resolve(self):
        wrong = self.check("UNKNOWN", [{**DOOR, "axis_deg": 90}])["small_gap_review"]
        self.assertEqual((wrong["missing"], len(wrong["extra"])), (["D01"], 1))
        pending = self.check("UNKNOWN", [{**DOOR, "kind": "pending"}])
        self.assertEqual(len(pending["small_gap_review"]["unresolved"]), 1)

    def test_hidden_wall_rejected(self):
        self.doc.layers.get("WALL").off()
        self.doc.saveas(self.path)
        data = self.check("UNKNOWN", [DOOR])
        self.assertEqual(data["small_gap_review"]["matched"], [])

    def test_offset_pair_not_geometric_confirmation(self):
        line = list(self.doc.modelspace())[1]
        line.translate(0, 20, 0)
        self.doc.saveas(self.path)
        data = self.check("UNKNOWN", [DOOR])
        self.assertEqual(data["small_gap_review"]["matched"], [])

    def test_axis_rotation_translation_and_tolerance(self):
        for line in self.doc.modelspace():
            line.rotate_z(1.5707963267948966)
            line.translate(9000, 12000, 0)
        self.doc.saveas(self.path)
        key = {**DOOR, "axis_deg": 90, "center_mm": [9000, 13251]}
        self.assertEqual(self.check("FLAG", [key])["doors"][0]["measured_mm"], 500)
        outside = self.check("UNKNOWN", [{**key, "center_mm": [9000, 13251.01]}])
        self.assertEqual(outside["small_gap_review"]["missing"], ["D01"])

    def test_independent_label_does_not_resolve_conflicting_markers(self):
        for name in ("M0921", "M1021"):
            self.doc.blocks.new(name)
            self.doc.modelspace().add_blockref(name, (1250, 0))
        self.doc.saveas(self.path)
        data = self.check("UNKNOWN", [DOOR])
        self.assertEqual(data["small_gap_review"]["unresolved"][0]["reason"],
                         "multiple_nearby_markers")

    def test_bad_locations_ids_and_custom_window(self):
        for items in ([DOOR, {**DOOR, "id": "d01"}],
                      [{**DOOR, "center_mm": [False, 0]}],
                      [{**DOOR, "axis_deg": 180}]):
            with self.subTest(items=items):
                self.assertIn("invalid_or_duplicate_register_item",
                              self.check("UNKNOWN", items)["reasons"])
        cmd = [sys.executable, str(ROOT / "scripts/check_clear_width.py"),
               str(self.path), "--small-gap-register", str(self.path.with_suffix(".json")),
               "--small-gap-pin", register(self.path, [DOOR]), "--gap-min", "400", "--json"]
        p = subprocess.run(cmd, capture_output=True, timeout=30)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(json.loads(p.stdout)["screening_status"], "UNKNOWN")
