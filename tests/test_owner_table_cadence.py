"""v0.4.7 regressions; all drawings and workbooks are generated test fixtures."""
from pathlib import Path
import sys
import tempfile
import unittest

import ezdxf

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"scripts"),str(ROOT/"examples/owner_review")]
from owner_cold import screen
from owner_review import review
from owner_sources import CAD_LIMIT, XLSX_LIMIT
from make_demo import build, file_sha, save_case


class Sparse(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name)

    def make_table(self, values):
        d=ezdxf.new("R2010")
        m=d.modelspace()
        m.add_text("设备编号",height=100,dxfattribs={"insert":(0,5000)})
        m.add_text("额定输入功率",height=100,dxfattribs={"insert":(1400,5000)})
        for y,id,candidates in values:
            m.add_text(id,height=100,dxfattribs={"insert":(0,y)})
            for i,v in enumerate(candidates):
                m.add_text(v,height=100,dxfattribs={"insert":(1400+i*70,y)})
        p=self.root/"table.dxf"
        d.saveas(p)
        return p

    def run_table(self,values):
        p=self.make_table(values)
        r=screen(self.root,[p.name])
        self.assertEqual(r["drawing"]["counts"]["CONFIRMED"],0)
        return r["drawing"]["findings"]

    def test_5x_contiguous_aligned_rows_locate_both(self):
        facts=self.run_table([(4500,"PU-101",["8 kW"]),(4000,"PU-102",["9 kW"])])
        picked=[f for f in facts if f["object"]]
        self.assertEqual({f["object"] for f in picked},{"PU-101","PU-102"})
        doc=ezdxf.readfile(self.root/"table.dxf")
        for f in picked:
            e,=f["evidence"]
            self.assertEqual(doc.entitydb[e["handle"]].dxf.text,e["observed_text"])
            self.assertEqual(doc.entitydb[e["object_cell_handle"]].dxf.text,f["object"])

    def test_far_lone_row_left_pending(self):
        rows=self.run_table([(4500,"PU-101",["8 kW"])])
        self.assertFalse(any(f["object"] for f in rows))
        self.assertTrue(any("cold_table_spacing_unproved" in f.get("reasons",[]) for f in rows))

    def test_sparse_interval_not_regular(self):
        rows=self.run_table([(4500,"PU-101",["8 kW"]),(3900,"PU-102",["9 kW"])])
        self.assertFalse(any(f["object"] for f in rows))
        self.assertTrue(any("cold_table_spacing_unproved" in f.get("reasons",[]) for f in rows))

    def test_same_device_twice_does_not_establish_independent_sparse_rows(self):
        rows=self.run_table([(4500,"PU-101",["8 kW"]),(4000,"PU-101",["9 kW"])])
        self.assertFalse(any(f["object"] for f in rows))

    def test_dont_jump_to_a_new_sparse_fragment_after_dense_rows(self):
        rows=self.run_table([(4700,"PU-101",["8 kW"]),(4200,"PU-302",["9 kW"]),(3700,"PU-303",["10 kW"])])
        self.assertEqual({f["object"] for f in rows if f["object"]},{"PU-101"})

    def test_values_with_wrong_field_units_do_not_justify_sparse_matching(self):
        rows=self.run_table([(4500,"PU-101",["8 mm"]),(4000,"PU-102",["9 mm"])])
        self.assertFalse(any(f["object"] for f in rows))

    def test_duplicate_number_in_sparse_cell_kept_ambiguous(self):
        rows=self.run_table([(4500,"PU-101",["8 kW"]),(4000,"PU-102",["9 kW","10 kW"])])
        pending,=[f for f in rows if f["object"]=="PU-102"]
        self.assertEqual((pending["status"],pending["kind"]),("PENDING","COLD_TABLE_AMBIGUOUS"))
        self.assertEqual({e["observed_text"] for e in pending["evidence"]},{"9 kW","10 kW"})
        self.assertEqual(len({e["handle"] for e in pending["evidence"]}),2)
        self.assertNotIn("provisional_values",pending)

    def test_oversize_is_an_explicit_separate_coverage_issue(self):
        p=self.make_table([(4500,"PU-101",["8 kW"]),(4000,"PU-102",["9 kW"])])
        for f,limit in (("large.dxf",CAD_LIMIT),("large.xlsx",XLSX_LIMIT)):
            with (self.root/f).open("xb") as fh:
                fh.truncate(limit+1)
        r=screen(self.root,[p.name,"large.dxf","large.xlsx"])
        a,=[f for f in r["drawing"]["findings"] if f.get("reason")=="cold_selected_file_too_large"]
        self.assertEqual(a["evidence"][0]["reading_limit_bytes"],CAD_LIMIT)
        self.assertEqual(r["boq"]["findings"][0]["reason"],"cold_selected_file_too_large")
        self.assertEqual(r["boq"]["findings"][0]["evidence"][0]["reading_limit_bytes"],XLSX_LIMIT)
        self.assertEqual({f["object"] for f in r["drawing"]["findings"] if f["object"]},{"PU-101","PU-102"})


class DoubleRole(unittest.TestCase):
    def test_two_roles_one_hash_does_not_corroborate_itself(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        root=Path(t.name)/"synthetic"
        case,_=build(root)
        d=case["drawings"][0]
        second=case["drawings"][1]
        p=root/d["file"]
        doc=ezdxf.readfile(p)
        doc.modelspace().add_text("FFU-01 | 设计数量=12 台",height=100,
                                 dxfattribs={"layer":d["layer"],"insert":(120,1800)})
        doc.saveas(p)
        d.update(role="both",sha256=file_sha(p))
        case["drawings"]=[d,second]
        b=review(root,"case.json",pin=save_case(root,case))
        self.assertEqual(b["drawing"]["counts"]["CONFIRMED"],1)
        a,=[f for f in b["boq"]["findings"] if f["kind"]=="BOQ_QUANTITY_DIFFERENCE"]
        self.assertEqual(a["object"],"FFU-01")
        self.assertEqual(a["evidence"][0]["sha256"],d["sha256"])
        case["drawings"]=[d]
        a=review(root,"case.json",track="drawing",pin=save_case(root,case))
        self.assertEqual(a["drawing"]["counts"]["CONFIRMED"],0)


if __name__=="__main__":
    unittest.main()
