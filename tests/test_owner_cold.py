"""Cold fixtures deliberately supply no case, layer profile or issued manifest."""
import asyncio
from pathlib import Path
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import ezdxf
from openpyxl import load_workbook

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"scripts"),str(ROOT/"examples/owner_review")]
from make_cold_demo import build
from owner_cold import screen
from owner_evidence_page import render_evidence_page

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
except ImportError:
    ClientSession=None

DRAW=["暖通平面.dxf","电气设备表.dxf"]
TABLE="设备安装.xlsx"


class ColdIntake(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name)/"no_case"
        build(self.root)

    def book(self, adjust):
        path=self.root/TABLE
        b=load_workbook(path)
        try:
            adjust(b.active)
            b.save(path)
        finally:
            b.close()

    def modify_cad(self, adjust):
        path=self.root/DRAW[1]
        d=ezdxf.readfile(path)
        adjust(d.modelspace())
        d.saveas(path)

    def picks(self,r,side,kind):
        return [f for f in r[side]["findings"] if f["kind"]==kind]

    def test_only_drawing_cold_and_handles_reopen(self):
        self.assertEqual(sorted(p.name for p in self.root.iterdir()),sorted([*DRAW,TABLE]))
        with patch("owner_cold._xlsx_book",side_effect=AssertionError("must not open workbook")):
            out=screen(self.root,DRAW)
        self.assertEqual((out["track"],out["boq"]["status"]),("drawing","NOT_RUN"))
        a,=self.picks(out,"drawing","COLD_PARAMETER_HINT_DIFFERENT")
        self.assertEqual((a["object"],a["status"],a["provisional_values"]),("AHU-23","PENDING",["11000","12500.0"]))
        for e in a["evidence"]:
            f=self.root/e["file"]
            self.assertEqual(e["sha256"],hashlib.sha256(f.read_bytes()).hexdigest())
            obj=ezdxf.readfile(f).entitydb[e["handle"]]
            self.assertEqual(obj.dxf.text,e["observed_text"])
        table=a["evidence"][1]
        verts=ezdxf.readfile(self.root/table["file"]).entitydb
        self.assertEqual(verts[table["object_cell_handle"]].dxf.text,"AHU-23")
        self.assertIn("kW",verts[table["unit_header_handle"]].dxf.text)
        x,=self.picks(out,"drawing","COLD_PARAMETER_HINT_EQUIVALENT")
        self.assertEqual((x["status"],x["object"]),("PENDING","PUMP-7"))
        self.assertFalse(out["independently_pinned"])

    def test_existing_excel_candidate_rows_not_quantities_or_duplicate(self):
        r=screen(self.root,[*DRAW,TABLE])
        src=load_workbook(self.root/TABLE); sheet=src["设备安装清单"]
        self.addCleanup(src.close)
        self.assertEqual(r["boq"]["counts"]["CONFIRMED"],0)
        f,=[a for a in self.picks(r,"boq","COLD_BOQ_POSSIBLE_ROW") if a["object"]=="AHU-23"]
        self.assertEqual(f["reason"],"cold_multiple_boq_rows")
        self.assertEqual([e["row"] for e in f["evidence"]],[4,6])
        for e in f["evidence"]:
            self.assertIn("AHU-23",sheet[e["object_token_cell"]].value)
            self.assertNotIn("raw_quantity",e)
        self.assertNotIn("delta",str(r["boq"]))

    def test_wrong_hint_keeps_the_same_drawing_analysis(self):
        a=screen(self.root,DRAW)
        self.book(lambda w:w.__setitem__("B2","ARCHIVED-OLDER"))
        b=screen(self.root,[*DRAW,TABLE])
        self.assertEqual(a["drawing"],b["drawing"])
        q,=b["boq"]["findings"]
        self.assertEqual(q["kind"],"COLD_BOQ_ISSUE_HINT_MISMATCH")
        self.assertEqual(q["evidence"][0]["issue_hint_cell"],"B2")
        self.assertNotIn("row",q["evidence"][0])

    def test_no_issue_hint_is_not_accepted_as_same_issue(self):
        self.book(lambda w:w.__setitem__("B2",None))
        b=screen(self.root,[*DRAW,TABLE])
        self.assertEqual(b["boq"]["counts"]["CONFIRMED"],0)
        self.assertEqual(b["boq"]["findings"][0]["kind"],"COLD_BOQ_ISSUE_UNPROVEN")
        self.assertTrue(self.picks(b,"boq","COLD_BOQ_POSSIBLE_ROW"))

    def test_different_floors_never_cross_join(self):
        self.modify_cad(lambda s: setattr(next(e for e in s if e.dxf.text.startswith("楼层")).dxf,
                                          "text","楼层：3F"))
        r=screen(self.root,DRAW)
        self.assertFalse(self.picks(r,"drawing","COLD_PARAMETER_HINT_DIFFERENT"))
        self.assertTrue(self.picks(r,"drawing","COLD_PARAMETER_READINGS_PENDING"))

    def test_natural_prefix_unit_in_value_and_ambiguous_neighbor(self):
        first=self.root/DRAW[0]
        d=ezdxf.readfile(first)
        a=next(e for e in d.modelspace() if e.dxf.text.startswith("AHU-23"))
        a.dxf.text="空气处理机 AHU-23 额定输入功率 11 kW"
        d.saveas(first)
        def change(m):
            items={e.dxf.text:e for e in m}
            items["额定输入功率（kW）"].dxf.text="额定输入功率"
            items["12.5"].dxf.text="12.5 kW"
            items["0.9"].dxf.text="900 W"
            m.add_text("5 kW",height=90,dxfattribs={"insert":(1440,1384)})
        self.modify_cad(change)
        r=screen(self.root,DRAW)
        a,=self.picks(r,"drawing","COLD_PARAMETER_HINT_DIFFERENT")
        self.assertEqual(a["object"],"AHU-23")
        q,=self.picks(r,"drawing","COLD_TABLE_AMBIGUOUS")
        self.assertEqual((q["object"],q["status"]),("PUMP-7","PENDING"))
        self.assertEqual({e["observed_text"] for e in q["evidence"]},{"900 W","5 kW"})
        self.assertFalse(self.picks(r,"drawing","COLD_PARAMETER_HINT_EQUIVALENT"))

    def test_actual_xref_does_not_become_missing_or_number(self):
        def add(s):
            s.doc.add_xref_def("outsourced.dxf","X-SYN")
            s.add_blockref("X-SYN",(0,0))
        self.modify_cad(add)
        r=screen(self.root,DRAW)
        self.assertFalse(self.picks(r,"drawing","COLD_PARAMETER_HINT_DIFFERENT"))
        self.assertTrue(any("drawing_has_xref_dependency" in f.get("reasons",[])
                            for f in r["drawing"]["findings"]))

    def test_unreadable_native_and_workbook_only_are_distinct(self):
        (self.root/"original.dwg").write_bytes(b"AC1018-SYNTHETIC-NOT-VALID")
        r=screen(self.root,["original.dwg"])
        q,=r["drawing"]["findings"]
        self.assertEqual(q["reason"],"native_dwg_semantics_pending")
        self.assertNotIn("handle",q["evidence"][0])
        with patch("owner_cold._xlsx_book",side_effect=AssertionError("no book comparison")):
            x=screen(self.root,[TABLE])
        self.assertEqual(x["drawing"]["status"],"NOT_RUN")
        self.assertEqual(x["boq"]["findings"][0]["kind"],"COLD_BOQ_DRAWING_REQUIRED")

    def test_duplicate_candidate_table_headings_are_ambiguous(self):
        self.book(lambda w:w.__setitem__("G3","单位"))
        r=screen(self.root,[*DRAW,TABLE])
        self.assertFalse(self.picks(r,"boq","COLD_BOQ_POSSIBLE_ROW"))
        self.assertTrue(self.picks(r,"boq","COLD_WORKBOOK_COVERAGE_PENDING"))

    def test_reject_unapproved_paths_dont_promote_raw_statements(self):
        r=screen(self.root,["../different.dxf"])
        self.assertEqual(r["drawing"]["findings"][0]["reason"],"unexpected_input_path_or_type")
        r=screen(self.root,[*DRAW,TABLE])
        x=render_evidence_page(r)
        self.assertIn("AHU-23 额定输入功率：11 kW",x)
        self.assertIn("额定输入功率（kW）",x)
        self.assertIn("清单候选行定位",x)
        self.assertNotIn("图减清单",x)
        self.assertNotIn("· 已证差异</span> <",x.replace("0 · 已证差异</span> <",""))
        f=r["drawing"]["findings"][0]
        f["evidence"][0]["observed_text"]="<b>literal</b>"
        x=render_evidence_page(r)
        self.assertIn("&lt;b&gt;literal&lt;/b&gt;",x)
        self.assertNotIn("<b>literal</b>",x)

    @unittest.skipUnless(ClientSession is not None,"need stdio dependency")
    def test_real_cli_and_mcp_without_case_agree(self):
        async def run():
            params=StdioServerParameters(command=sys.executable,args=[
                str(ROOT/"mcp_server/server.py"),"--project-root",str(self.root)],cwd=str(ROOT))
            async with stdio_client(params) as (rd,wr):
                async with ClientSession(rd,wr) as s:
                    await s.initialize()
                    t,=[t for t in (await s.list_tools()).tools if t.name=="screen_owner_inputs"]
                    self.assertEqual(t.inputSchema["required"],["inputs"])
                    self.assertTrue(t.annotations.readOnlyHint)
                    for inputs in (DRAW,[*DRAW,TABLE]):
                        got=await s.call_tool(t.name,{"inputs":inputs})
                        self.assertFalse(got.isError)
                        cli=json.loads(subprocess.check_output([sys.executable,str(ROOT/"scripts/review_cli.py"),
                            "owner-screen","--project-root",str(self.root),"--",*inputs],encoding="utf-8"))
                        self.assertEqual(got.structuredContent,cli)
                    self.book(lambda w:w.__setitem__("B2","ARCHIVED-OLDER"))
                    wrong=await s.call_tool(t.name,{"inputs":[*DRAW,TABLE]})
                    self.assertEqual(wrong.structuredContent["boq"]["findings"][0]["kind"],
                                     "COLD_BOQ_ISSUE_HINT_MISMATCH")
        asyncio.run(run())


if __name__=="__main__":
    unittest.main()
