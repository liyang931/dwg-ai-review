"""Synthetic spatial template tests; private project templates are not fixtures."""
import hashlib
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
import ezdxf

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from title_cells import extract_cells,run

def template():
    return {"图名":{"label":[0,.65,.3,.9],"value":[.35,.65,.9,.9]},
            "图号":{"label":[0,.35,.3,.6],"value":[.35,.35,.9,.6]},
            "比例":{"label":[0,.05,.3,.3],"value":[.35,.05,.9,.3]}}

def frame(fid="S1",offset=0):
    return {"frame_id":fid,"layout":"Model","template":"T",
            "origin":[offset,0],"x_corner":[offset+1000,0],"y_corner":[offset,1000]}

def spec(*frames):
    return {"templates":{"T":template()},"frames":list(frames or [frame()])}

def populate(layout,number="S1",offset=0):
    for label,value,y in (("图名","Equipment plan",750),("图号",number,450),("比例","1:100",150)):
        layout.add_text(label,dxfattribs={"insert":(offset+100,y),"height":10})
        layout.add_text(value,dxfattribs={"insert":(offset+500,y),"height":10})

class TestTitleCells(unittest.TestCase):
    def setUp(self):
        self.doc=ezdxf.new("R2010")
        self.doc.header["$INSUNITS"]=4
        self.model=self.doc.modelspace()

    def test_separate_label_and_value(self):
        populate(self.model)
        r=extract_cells(self.doc,spec())
        self.assertEqual(r["recognized_fields"],3)
        self.assertEqual(r["frames"][0]["fields"],{"图名":"Equipment plan","图号":"S1","比例":"1:100"})
        self.assertEqual(r["screening_status"],"UNKNOWN")
        self.assertFalse(r["inventory_complete"])

    def test_multiple_frames_independent(self):
        populate(self.model,"S1")
        populate(self.model,"S2",2000)
        r=extract_cells(self.doc,spec(frame(),frame("S2",2000)))
        self.assertEqual([x["fields"]["图号"] for x in r["frames"]],["S1","S2"])

    def test_outside_text_not_borrowed(self):
        populate(self.model)
        values=list(self.model.query("TEXT"))
        self.model.delete_entity(values[3])
        self.model.add_text("OTHER",dxfattribs={"insert":(1500,450)})
        r=extract_cells(self.doc,spec())
        self.assertIsNone(r["frames"][0]["fields"]["图号"])

    def test_duplicate_value_ambiguous(self):
        populate(self.model)
        self.model.add_text("S2",dxfattribs={"insert":(600,450)})
        r=extract_cells(self.doc,spec())
        self.assertIsNone(r["frames"][0]["fields"]["图号"])
        self.assertEqual(len(r["frames"][0]["evidence"]["图号"]["value_cell"]),2)

    def test_wrong_label_not_paired(self):
        populate(self.model)
        list(self.model.query("TEXT"))[2].dxf.text="设备编号"
        self.assertIsNone(extract_cells(self.doc,spec())["frames"][0]["fields"]["图号"])

    def test_overlapping_frames_rejected(self):
        with self.assertRaises(ValueError):
            extract_cells(self.doc,spec(frame(),frame("S2",500)))

    def test_overlapping_cells_rejected(self):
        s=spec()
        s["templates"]["T"]["图号"]["label"]=[0,.65,.3,.9]
        with self.assertRaises(ValueError):
            extract_cells(self.doc,s)

    def test_rotated_nested_block(self):
        block=self.doc.blocks.new("TITLE")
        populate(block)
        parent=self.doc.blocks.new("WRAPPER")
        inner=parent.add_blockref("TITLE",(0,0))
        top=self.model.add_blockref("WRAPPER",(3000,4000),dxfattribs={"rotation":90})
        fr=frame()
        fr.update(origin=[3000,4000],x_corner=[3000,5000],y_corner=[2000,4000])
        r=extract_cells(self.doc,spec(fr))
        self.assertEqual(r["recognized_fields"],3)
        evidence=r["frames"][0]["evidence"]["图号"]["value_cell"][0]
        self.assertEqual([x["insert_handle"] for x in evidence["insert_path"]],
                         [top.dxf.handle,inner.dxf.handle])
        self.assertAlmostEqual(evidence["anchor_xy"][0],2550)
        self.assertAlmostEqual(evidence["anchor_xy"][1],4500)

    def test_attached_attribute_not_double_transformed(self):
        b=self.doc.blocks.new("TITLE")
        b.add_text("图号",dxfattribs={"insert":(100,450)})
        b.add_attdef("SHEET_NO",insert=(500,450))
        i=self.model.add_blockref("TITLE",(2000,0))
        i.add_auto_attribs({"SHEET_NO":"A01"})
        r=extract_cells(self.doc,spec(frame("S1",2000)))
        e=r["frames"][0]["evidence"]["图号"]["value_cell"][0]
        self.assertEqual(e["handle"],i.attribs[0].dxf.handle)
        self.assertEqual(e["anchor_xy"],[2500,450])
        self.assertEqual(r["frames"][0]["fields"]["图号"],"A01")

    def test_calibration_digest_binding(self):
        populate(self.model)
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"sample.dxf"
            c=Path(tmp)/"calibration.json"
            self.doc.saveas(p)
            s=spec()
            s["drawing_sha256"]=hashlib.sha256(p.read_bytes()).hexdigest()
            c.write_text(json.dumps(s,ensure_ascii=False),encoding="utf-8")
            self.assertEqual(run(p,c)["recognized_fields"],3)
            s["drawing_sha256"]="0"*64
            c.write_text(json.dumps(s),encoding="utf-8")
            with self.assertRaises(ValueError):
                run(p,c)
