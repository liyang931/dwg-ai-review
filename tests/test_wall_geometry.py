"""Geometry normalization and provenance regressions using synthetic DXF."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import ezdxf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from wall_geometry import extract_wall_segments


class TestWallGeometry(unittest.TestCase):
    def setUp(self):
        self.doc = ezdxf.new("R2010")
        self.doc.header["$INSUNITS"] = 4
        self.doc.layers.new("WALL")
        self.model = self.doc.modelspace()

    def poly(self, points, **kwargs):
        return self.model.add_lwpolyline(points, dxfattribs={"layer":"WALL"},
                                        **kwargs)

    def test_polyline_provenance(self):
        p = self.poly([(0,0),(1000,0),(1000,1000)])
        seg, src, reasons = extract_wall_segments(self.doc,"WALL")
        self.assertFalse(reasons)
        self.assertEqual(seg,[((0,0),(1000,0)),((1000,0),(1000,1000))])
        self.assertEqual([s["handle"] for s in src],[p.dxf.handle]*2)
        self.assertEqual([s["segment_index"] for s in src],[0,1])

    def test_curve_rejected(self):
        self.poly([(0,0,1),(1000,0,0)],format="xyb")
        self.assertTrue(extract_wall_segments(self.doc,"WALL")[2])

    def test_width_rejected(self):
        self.poly([(0,0,200,200),(1000,0,0,0)],format="xyse")
        self.assertTrue(extract_wall_segments(self.doc,"WALL")[2])

    def test_nonplanar_rejected(self):
        self.model.add_line((0,0,1),(1000,0,1),dxfattribs={"layer":"WALL"})
        self.assertTrue(extract_wall_segments(self.doc,"WALL")[2])

    def test_zero_length_rejected(self):
        self.model.add_line((0,0),(0,0),dxfattribs={"layer":"WALL"})
        self.assertTrue(extract_wall_segments(self.doc,"WALL")[2])

    def test_unsupported_on_target_layer(self):
        self.model.add_circle((0,0),100,dxfattribs={"layer":"WALL"})
        self.assertTrue(extract_wall_segments(self.doc,"WALL")[2])

    def test_polyline_screening_with_exact_sources(self):
        a = self.poly([(0,0),(1000,0)])
        b = self.poly([(1850,0),(3000,0)])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"synthetic.dxf"
            self.doc.saveas(path)
            p = subprocess.run([sys.executable,str(ROOT/"scripts"/"check_clear_width.py"),
                                str(path),"--json"],capture_output=True,
                               text=True,timeout=30)
            self.assertEqual(p.returncode,1,p.stderr)
            r = json.loads(p.stdout)
            self.assertEqual(r["screening_status"],"FLAG")
            self.assertEqual(r["compliance_status"],"UNKNOWN")
            self.assertEqual(r["doors"][0]["measured_mm"],850)
            self.assertEqual([s["handle"] for s in r["doors"][0]["source_segments"]],
                             [a.dxf.handle,b.dxf.handle])
