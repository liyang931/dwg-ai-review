"""Synthetic regression for the code-generated evidence rendering contract."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import ezdxf

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from render_width_evidence import render_candidate

NS={"s":"http://www.w3.org/2000/svg"}


def sample():
    return {"type":"door","measured_mm":850,"below_min_width":True,
            "midpoint":[1425,0],"source_segments":[
              {"handle":"A","segment_index":0,"endpoints_xy_mm":[[0,0],[1000,0]]},
              {"handle":"B","segment_index":0,"endpoints_xy_mm":[[1850,0],[3000,0]]}]}


class TestEvidenceSVG(unittest.TestCase):
    def test_deterministic(self):
        self.assertEqual(render_candidate(sample(),900,"a"*64),
                         render_candidate(sample(),900,"a"*64))

    def test_metadata_preserves_sources(self):
        root=ET.fromstring(render_candidate(sample(),900,"a"*64))
        m=json.loads(root.find("s:metadata",NS).text)
        self.assertEqual(m["candidate"],sample())
        self.assertEqual(m["compliance_status"],"UNKNOWN")
        self.assertEqual(m["source_sha256"],"a"*64)

    def test_svg_escapes_untrusted_label(self):
        d=sample()
        d["source_segments"][0]["handle"]="<script>alert(1)</script>"
        root=ET.fromstring(render_candidate(d,900,"a"*64))
        self.assertEqual(root.findall(".//s:script",NS),[])

    def test_inconsistent_flag_rejected(self):
        d=sample()
        d["below_min_width"]=False
        with self.assertRaises(ValueError):
            render_candidate(d,900,"a"*64)

    def test_nonfinite_rejected(self):
        d=sample()
        d["source_segments"][0]["endpoints_xy_mm"][0][0]=float("nan")
        with self.assertRaises(ValueError):
            render_candidate(d,900,"a"*64)

    def test_local_cli_binds_actual_dxf_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            drawing=Path(tmp)/"input.dxf"
            output=Path(tmp)/"evidence.svg"
            doc=ezdxf.new("R2010")
            doc.header["$INSUNITS"]=4
            doc.layers.new("WALL")
            m=doc.modelspace()
            m.add_line((0,0),(1000,0),dxfattribs={"layer":"WALL"})
            m.add_line((1850,0),(3000,0),dxfattribs={"layer":"WALL"})
            doc.saveas(drawing)
            h=hashlib.sha256(drawing.read_bytes()).hexdigest()
            cmd=[sys.executable,str(ROOT/"scripts"/"render_width_evidence.py"),
                 str(drawing),str(output),"--min-width","900"]
            p=subprocess.run(cmd,capture_output=True,text=True,timeout=60)
            self.assertEqual(p.returncode,0,p.stderr)
            data=output.read_bytes()
            root=ET.fromstring(data)
            meta=json.loads(root.find("s:metadata",NS).text)
            self.assertEqual(meta["source_sha256"],h)
            self.assertEqual(meta["candidate"]["measured_mm"],850)
            self.assertEqual(hashlib.sha256(drawing.read_bytes()).hexdigest(),h)
            p=subprocess.run(cmd,capture_output=True,text=True,timeout=60)
            self.assertEqual(p.returncode,2)
            self.assertEqual(output.read_bytes(),data)
