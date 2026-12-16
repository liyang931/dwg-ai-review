"""Synthetic title templates and negative/ambiguous controls."""
import sys
import unittest
from pathlib import Path
import tempfile
import ezdxf

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from title_inventory import extract_inventory
from check_title_block import review_files

class TestTitleInventory(unittest.TestCase):
    def setUp(self):
        self.doc=ezdxf.new("R2010")
        self.doc.header["$INSUNITS"]=4
        self.model=self.doc.modelspace()

    def title(self,name="TITLE"):
        b=self.doc.blocks.new(name)
        for i,tag in enumerate(("DRAWING_TITLE","DRAWING_NO","SCALE")):
            b.add_attdef(tag,insert=(0,i*10))
        return b

    def insert(self,layout,name,number,title="Equipment layout",scale="1:100",point=(0,0)):
        i=layout.add_blockref(name,point)
        i.add_auto_attribs({"DRAWING_TITLE":title,"DRAWING_NO":number,"SCALE":scale})
        return i

    def test_two_frames_separate(self):
        self.title()
        a=self.insert(self.model,"TITLE","A01")
        b=self.insert(self.model,"TITLE","A02",point=(10000,0))
        r=extract_inventory(self.doc)
        self.assertEqual(r["complete_candidate_count"],2)
        self.assertEqual([c["fields"]["图号"] for c in r["candidates"]],["A01","A02"])
        self.assertEqual([c["insert_path"][0]["insert_handle"] for c in r["candidates"]],
                         [a.dxf.handle,b.dxf.handle])
        self.assertFalse(r["inventory_complete"])

    def test_nested_attributes(self):
        self.title()
        outer=self.doc.blocks.new("OUTER")
        inner=self.insert(outer,"TITLE","N01")
        top=self.model.add_blockref("OUTER",(100,200),dxfattribs={"rotation":90})
        r=extract_inventory(self.doc)
        c=r["candidates"][0]
        self.assertEqual(c["fields"]["图名"],"Equipment layout")
        self.assertEqual([p["insert_handle"] for p in c["insert_path"]],
                         [top.dxf.handle,inner.dxf.handle])
        self.assertEqual(c["evidence"]["图号"][0]["handle"],inner.attribs[1].dxf.handle)

    def test_paperspace(self):
        self.title()
        lay=self.doc.layouts.new("Sheet-A")
        self.insert(lay,"TITLE","P01")
        self.assertEqual(extract_inventory(self.doc)["candidates"][0]["layout"],"Sheet-A")

    def test_unreferenced_definition_not_counted(self):
        b=self.doc.blocks.new("UNUSED")
        b.add_text("图号：X01")
        self.assertEqual(extract_inventory(self.doc)["candidate_count"],0)

    def test_unrelated_parts_not_merged(self):
        a=self.doc.blocks.new("A")
        a.add_text("图名：Layout")
        b=self.doc.blocks.new("B")
        b.add_text("图号：A01")
        self.model.add_blockref("A",(0,0))
        self.model.add_blockref("B",(0,0))
        r=extract_inventory(self.doc)
        self.assertEqual(r["candidate_count"],2)
        self.assertEqual(r["complete_candidate_count"],0)

    def test_loose_duplicate_fields_ambiguous(self):
        for s in ("图名：Same","图名：Same","图号：A01","比例：1:100"):
            self.model.add_text(s)
        self.assertEqual(extract_inventory(self.doc)["candidates"][0]["status"],"AMBIGUOUS")

    def test_mtext_and_title_spaces(self):
        self.model.add_mtext("图纸名称：一层 设备布置图\\P图纸编号：A01\\P绘图比例：1/100")
        c=extract_inventory(self.doc)["candidates"][0]
        self.assertEqual(c["fields"],{"图名":"一层 设备布置图","图号":"A01","比例":"1:100"})

    def test_unknown_template_not_a_missing_field(self):
        self.model.add_text("General notes")
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"unknown.dxf"
            self.doc.saveas(p)
            r=review_files([str(p)])
            self.assertEqual(r["screening_status"],"UNKNOWN")
            self.assertEqual(r["issues"],[])
            self.assertIsNone(r["passed"])

    def test_two_frames_same_number_different_title(self):
        self.title()
        self.insert(self.model,"TITLE","A01","Plan A")
        self.insert(self.model,"TITLE","A01","Plan B")
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"two.dxf"
            self.doc.saveas(p)
            r=review_files([str(p)])
            self.assertEqual(r["screening_status"],"FLAG")
            self.assertEqual(r["issues"][0]["field"],"图名")
            self.assertEqual(r["compliance_status"],"UNKNOWN")

    def test_unrecognized_scale_keeps_unknown(self):
        self.title()
        self.insert(self.model,"TITLE","A01",scale="unspecified")
        c=extract_inventory(self.doc)["candidates"][0]
        self.assertEqual(c["status"],"PARTIAL")
        self.assertIsNone(c["fields"]["比例"])
