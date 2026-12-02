"""Counterexamples discovered by reviewing the green 148-test baseline."""
import sys
import math
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import ezdxf
from ezdxf.xclip import XClip

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from check_clear_width import find_door_openings, find_corridors
from wall_geometry import extract_wall_segments
from render_width_evidence import render_candidate


class TestGapTopology(unittest.TestCase):
    def gaps(self,segments):
        return find_door_openings(segments,600,2000,1,50)

    def test_filled_gap_not_a_door(self):
        self.assertEqual(self.gaps([((0,0),(1000,0)),((1850,0),(3000,0)),
                                    ((1000,0),(1850,0))]),[])

    def test_partial_fill_rejects_outer_pair(self):
        s=[((0,0),(1000,0)),((2700,0),(4000,0)),((1800,0),(1900,0))]
        self.assertEqual(sorted(round(x[0],6) for x in self.gaps(s)),[800,800])

    def test_nearby_separate_wall_not_assumed_fill(self):
        s=[((0,0),(1000,0)),((1850,0),(3000,0)),((1000,20),(1850,20))]
        self.assertTrue(any(abs(x[0]-850)<1e-6 for x in self.gaps(s)))

    def test_rotated_filled_gap(self):
        s=[((0,0),(0,1000)),((0,1850),(0,3000)),((0,1000),(0,1850))]
        self.assertEqual(self.gaps(s),[])


class TestCorridorDistance(unittest.TestCase):
    def test_endpoint_and_pair_order_invariant(self):
        a=((0,0),(5000,0))
        b=((0,1000),(5000,950))
        values=[]
        for x,y in ((a,b),(a,b[::-1]),(b,a),(b[::-1],a[::-1])):
            r=find_corridors([x,y],0,3000,2000,1)
            self.assertEqual(len(r),1)
            values.append(r[0])
        for v in values:
            self.assertAlmostEqual(v,values[0],places=8)
        # Independent analytic oracle: all points of b have y >= 950;
        # b's right endpoint is exactly 950 mm above a's right endpoint.
        self.assertAlmostEqual(values[0],950.0,places=8)

    def test_rotation_and_translation_invariant(self):
        a=((0,0),(5000,0))
        b=((0,1000),(5000,950))
        angle=math.radians(37)
        def transform(p):
            x,y=p
            return (10000+x*math.cos(angle)-y*math.sin(angle),
                    -20000+x*math.sin(angle)+y*math.cos(angle))
        r=find_corridors([tuple(map(transform,a)),tuple(map(transform,b))],
                         0,3000,2000,1)
        self.assertEqual(len(r),1)
        self.assertAlmostEqual(r[0],950.0,places=7)

    def test_disjoint_projection_excluded(self):
        self.assertEqual(find_corridors([((0,0),(5000,0)),
                                         ((6000,950),(11000,950))],
                                        0,3000,2000,1),[])

    def test_threshold_range_uses_unrounded_distance(self):
        s=[((0,0),(5000,0)),((0,950.01),(5000,949.96))]
        self.assertEqual(find_corridors(s,950,3000,2000,1),[])
        r=find_corridors(s,0,3000,2000,1)
        self.assertAlmostEqual(r[0],949.96,places=8)

    def test_crossing_not_corridor(self):
        self.assertEqual(find_corridors([((0,0),(5000,0)),
                                         ((0,20),(5000,-20))],0,3000,2000,1),[])

    def test_parallel_width_unchanged(self):
        self.assertEqual(find_corridors([((0,0),(5000,0)),
                                         ((0,1500),(5000,1500))],1000,3000,2000,1),[1500])


class TestViewAndLineage(unittest.TestCase):
    def block(self):
        d=ezdxf.new("R2010")
        d.layers.new("WALL")
        b=d.blocks.new("W")
        b.add_line((0,0),(1000,0))
        i=d.modelspace().add_blockref("W",(0,0),dxfattribs={"layer":"WALL"})
        return d,i

    def test_clipped_block_rejected(self):
        d,i=self.block()
        XClip(i).set_block_clipping_path([(0,-10),(100,10)])
        self.assertTrue(any("XCLIP" in r for r in extract_wall_segments(d,"WALL")[2]))

    def test_zero_spacing_array_rejected(self):
        d,i=self.block()
        i.dxf.row_count=2
        self.assertTrue(extract_wall_segments(d,"WALL")[2])

    def test_svg_tooltip_has_full_instance_path(self):
        c={"type":"door","measured_mm":850,"below_min_width":True,
           "midpoint":[1425,0],"source_segments":[
              {"handle":"A","segment_index":0,"insert_path":[{"insert_handle":"P"},{"insert_handle":"Q"}],
               "endpoints_xy_mm":[[0,0],[1000,0]]},
              {"handle":"A","segment_index":0,"insert_path":[{"insert_handle":"R"}],
               "endpoints_xy_mm":[[1850,0],[3000,0]]}]}
        svg=ET.fromstring(render_candidate(c,900,"a"*64))
        titles=[n.text for n in svg.findall(".//{http://www.w3.org/2000/svg}title")]
        self.assertTrue(any("P/Q/A" in t for t in titles))
        self.assertTrue(any("R/A" in t for t in titles))
