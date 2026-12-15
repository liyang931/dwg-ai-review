"""Independent synthetic counterexamples; not GB engineering certification."""
import hashlib
import math
import sys
import tempfile
import unittest
from pathlib import Path

import ezdxf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from review_trust import canonical_hash, trust_reason
from check_egress_distance import sampled_distance, worst_vertex_distance, find_rooms


class TestTrust(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.artifact = self.root / "evidence.txt"
        self.artifact.write_bytes(b"reviewed artifact")
        h = hashlib.sha256(self.artifact.read_bytes()).hexdigest()
        ref = {"artifact_id": "e", "artifact_sha256": h}
        self.item = {"rule": {"source": ref.copy()}, "fact": {
            "applicable": True, "applicability_evidence": ref.copy(),
            "measurement_evidence": ref.copy(), "lower": "900"}}
        self.plan = ["obligation"]
        self.manifest = {"plan_sha256": canonical_hash(self.plan),
                         "approvals": {"obligation": canonical_hash(self.item)},
                         "artifacts": {"e": "evidence.txt"}}

    def reason(self):
        return trust_reason(self.plan, "obligation", self.item, self.manifest, self.root)

    def test_trusted(self):
        self.assertIsNone(self.reason())

    def test_missing_manifest(self):
        self.manifest = None
        self.assertEqual(self.reason(), "trusted_manifest_missing")

    def test_changed_value(self):
        self.item["fact"]["lower"] = "901"
        self.assertEqual(self.reason(), "approved_item_mismatch")

    def test_changed_plan(self):
        self.plan.append("other")
        self.assertEqual(self.reason(), "approved_plan_mismatch")

    def test_changed_artifact(self):
        self.artifact.write_bytes(b"tampered")
        self.assertEqual(self.reason(), "artifact_missing_or_hash_mismatch")

    def test_missing_artifact(self):
        self.artifact.unlink()
        self.assertEqual(self.reason(), "artifact_missing_or_hash_mismatch")

    def test_path_escape(self):
        self.manifest["artifacts"]["e"] = "../evidence.txt"
        self.assertEqual(self.reason(), "artifact_missing_or_hash_mismatch")

    def test_absolute_path(self):
        self.manifest["artifacts"]["e"] = str(self.artifact)
        self.assertEqual(self.reason(), "artifact_missing_or_hash_mismatch")


class TestSampling(unittest.TestCase):
    def test_four_corner_counterexample(self):
        room = [(0,0),(40000,0),(40000,40000),(0,40000)]
        self.assertEqual(worst_vertex_distance(room, room), 0)
        value, witness, count = sampled_distance(room, room)
        self.assertAlmostEqual(value, math.hypot(20000,20000))
        self.assertEqual(witness, (20000,20000))
        self.assertGreater(count, 4)

    def test_translation_and_rotation(self):
        room = [(0,0),(40000,0),(40000,40000),(0,40000)]
        transformed = [(100000-y,200000+x) for x,y in room]
        self.assertAlmostEqual(sampled_distance(room,room)[0],
                               sampled_distance(transformed,transformed)[0])

    def test_open_room_rejected(self):
        doc = ezdxf.new()
        doc.modelspace().add_lwpolyline([(0,0),(1,0),(1,1)],
                                      dxfattribs={"layer":"ROOM"})
        with self.assertRaises(ValueError):
            find_rooms(doc,"ROOM")

    def test_curved_room_rejected(self):
        doc = ezdxf.new()
        doc.modelspace().add_lwpolyline([(0,0,1),(1,0,0),(1,1,0)],
                                      format="xyb", close=True,
                                      dxfattribs={"layer":"ROOM"})
        with self.assertRaises(ValueError):
            find_rooms(doc,"ROOM")

    def test_self_intersection_rejected(self):
        doc = ezdxf.new()
        doc.modelspace().add_lwpolyline([(0,0),(1,1),(0,1),(1,0)], close=True,
                                      dxfattribs={"layer":"ROOM"})
        with self.assertRaises(ValueError):
            find_rooms(doc,"ROOM")
