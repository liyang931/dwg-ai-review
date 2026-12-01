"""Synthetic counterexamples for instance lineage and block transforms."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import ezdxf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from wall_geometry import extract_wall_segments


class TestNestedGeometry(unittest.TestCase):
    def setUp(self):
        self.doc=ezdxf.new("R2010")
        self.doc.header["$INSUNITS"]=4
        self.doc.layers.new("WALL")
        self.doc.layers.new("OTHER")
        self.m=self.doc.modelspace()

    def extract(self):
        return extract_wall_segments(self.doc,"WALL")

    def test_layer_zero_inherits(self):
        b=self.doc.blocks.new("W")
        leaf=b.add_line((0,0),(100,0))
        ins=self.m.add_blockref("W",(1000,2000),dxfattribs={"layer":"WALL"})
        segments,src,reasons=self.extract()
        self.assertFalse(reasons)
        self.assertEqual(segments,[((1000,2000),(1100,2000))])
        self.assertEqual(src[0]["handle"],leaf.dxf.handle)
        self.assertEqual(src[0]["source_layer"],"0")
        self.assertEqual(src[0]["insert_path"][0]["insert_handle"],ins.dxf.handle)

    def test_explicit_layer_overrides(self):
        b=self.doc.blocks.new("W")
        b.add_line((0,0),(100,0),dxfattribs={"layer":"WALL"})
        b.add_line((0,10),(100,10),dxfattribs={"layer":"OTHER"})
        self.m.add_blockref("W",(0,0),dxfattribs={"layer":"OTHER"})
        self.assertEqual(len(self.extract()[0]),1)

    def test_repeated_definition_distinct_instances(self):
        b=self.doc.blocks.new("W")
        leaf=b.add_line((0,0),(100,0))
        for x in (0,1000):
            self.m.add_blockref("W",(x,0),dxfattribs={"layer":"WALL"})
        seg,src,reasons=self.extract()
        self.assertFalse(reasons)
        self.assertEqual(len(seg),2)
        self.assertEqual([s["handle"] for s in src],[leaf.dxf.handle]*2)
        self.assertNotEqual(src[0]["insert_path"],src[1]["insert_path"])

    def test_base_point_and_nested_rotation_scale(self):
        b=self.doc.blocks.new("INNER",base_point=(100,0))
        leaf=b.add_line((100,0),(200,0))
        outer=self.doc.blocks.new("OUTER")
        inner=outer.add_blockref("INNER",(500,0),dxfattribs={"rotation":90})
        top=self.m.add_blockref("OUTER",(1000,2000),
                dxfattribs={"rotation":90,"xscale":2,"yscale":2,"zscale":2,"layer":"WALL"})
        seg,src,reasons=self.extract()
        self.assertFalse(reasons)
        self.assertEqual(len(seg),1)
        for got,want in zip(seg[0],[(1000,3000),(800,3000)]):
            for a,b in zip(got,want):
                self.assertAlmostEqual(a,b,places=7)
        self.assertEqual(src[0]["handle"],leaf.dxf.handle)
        self.assertEqual([x["insert_handle"] for x in src[0]["insert_path"]],
                         [top.dxf.handle,inner.dxf.handle])

    def test_mirror(self):
        b=self.doc.blocks.new("W")
        b.add_line((0,0),(100,0))
        self.m.add_blockref("W",(1000,0),dxfattribs={"xscale":-1,"layer":"WALL"})
        seg,_,reasons=self.extract()
        self.assertFalse(reasons)
        self.assertEqual(seg,[((1000,0),(900,0))])

    def test_nonuniform_rejected(self):
        b=self.doc.blocks.new("W")
        b.add_line((0,0),(100,0))
        self.m.add_blockref("W",(0,0),dxfattribs={"xscale":2,"layer":"WALL"})
        self.assertTrue(self.extract()[2])

    def test_array_rejected(self):
        b=self.doc.blocks.new("W")
        b.add_line((0,0),(100,0))
        self.m.add_blockref("W",(0,0),dxfattribs={"row_count":2,"row_spacing":100,"layer":"WALL"})
        self.assertTrue(self.extract()[2])

    def test_cycle_rejected(self):
        a=self.doc.blocks.new("A")
        b=self.doc.blocks.new("B")
        a.add_blockref("B",(0,0))
        b.add_blockref("A",(0,0))
        self.m.add_blockref("A",(0,0),dxfattribs={"layer":"WALL"})
        self.assertTrue(any("cyclic" in x for x in self.extract()[2]))

    def test_visit_budget_rejected(self):
        self.m.add_line((0,0),(100,0),dxfattribs={"layer":"WALL"})
        self.m.add_line((200,0),(300,0),dxfattribs={"layer":"WALL"})
        with patch("wall_geometry.MAX_VISITS",1):
            self.assertTrue(self.extract()[2])

    def test_segment_budget_rejected(self):
        self.m.add_line((0,0),(100,0),dxfattribs={"layer":"WALL"})
        self.m.add_line((200,0),(300,0),dxfattribs={"layer":"WALL"})
        with patch("wall_geometry.MAX_SEGMENTS",1):
            self.assertTrue(self.extract()[2])

    def test_cli_nested_door_gap(self):
        block=self.doc.blocks.new("W")
        block.add_line((0,0),(1000,0))
        block.add_line((1850,0),(3000,0))
        self.m.add_blockref("W",(10000,20000),dxfattribs={"layer":"WALL"})
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"nested.dxf"
            self.doc.saveas(path)
            p=subprocess.run([sys.executable,str(ROOT/"scripts"/"check_clear_width.py"),
                              str(path),"--json"],capture_output=True,text=True,timeout=30)
            self.assertEqual(p.returncode,1,p.stderr)
            r=json.loads(p.stdout)
            self.assertEqual(r["compliance_status"],"UNKNOWN")
            self.assertAlmostEqual(r["doors"][0]["measured_mm"],850)
            self.assertTrue(all(s["insert_path"] for s in r["doors"][0]["source_segments"]))
