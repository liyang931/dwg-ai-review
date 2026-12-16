"""Deterministic routing only; native parser capability is tested on separately pinned files."""
import json
from hashlib import sha256
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import dwg_question as q


class OriginalQuestion(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.drawing=Path(tmp.name)/"fixture.dwg"
        self.drawing.write_bytes(b"AC1032 fixture")
        self.pin=sha256(self.drawing.read_bytes()).hexdigest()
        self.raw={"schema":1,"mode":"native","sha":self.pin,"notices":0,"tangentWarnings":0,
                  "declarations":{"TCH_TEXT":1,"TCH_DRAWINGNAME":1,"TCH_OPENING":1,"TCH_WALL":1},
                  "blocks":[{"id":"A","role":"model","xref":False}],
                  "records":[self.row("B","TCH_TEXT",dict(text="测试不外传",xyz=[10,20,0],height=3,scale=100)),
                             self.row("C","TCH_DRAWINGNAME"),self.row("D","TCH_OPENING"),
                             self.row("E","TCH_WALL")]}

    @staticmethod
    def row(h,kind,f=None,child=None,owner="A"):
        return dict(handle=h,kind=kind,layer="LOCAL_ONLY",fields=f,owner=owner,child=child,array=False)

    def run_q(self,text,calls=1,**opts):
        with patch.object(q.dwg,"_reader",return_value=self.raw) as r:
            out=q.review(self.drawing,text,**opts)
            self.assertEqual(r.call_count,calls)
        self.assertEqual((out["compliance_status"],out["screening_status"]),("UNKNOWN","UNKNOWN"))
        self.assertIs(out["may_count"],False)
        self.assertIs(out["may_decide"],False)
        self.assertEqual(out["review_status"],"PENDING")
        return out

    def test_question_routes_in_one_parse_original_first(self):
        out=self.run_q("核对图名和设计说明")
        self.assertEqual(out["source_sha256"],self.pin)
        self.assertTrue(out["original_first"])
        self.assertEqual([c["status"] for c in out["checks"]],["UNKNOWN","CANDIDATES_ONLY"])
        a,b=out["checks"]
        self.assertEqual(a["items"][0]["target"]["class"],"TCH_DRAWINGNAME")
        self.assertEqual(b["items"][0]["target"]["class"],"TCH_TEXT")
        self.assertEqual(a["items"][0]["reason"],"field_not_supported_for_class")

    def test_disclosure_summary_by_default(self):
        out=self.run_q("文字")
        self.assertTrue(out["checks"][0]["items"][0]["text_held_local"])
        self.assertNotIn("测试不外传",json.dumps(out,ensure_ascii=False))
        self.assertNotIn("LOCAL_ONLY",json.dumps(out,ensure_ascii=False))
        self.assertNotIn("xyz",json.dumps(out,ensure_ascii=False))

    def test_explicit_allowed_fields_as_candidate(self):
        out=self.run_q("文字",include_text=True)
        item=out["checks"][0]["items"][0]
        self.assertEqual(item["evidence"]["text"],"测试不外传")
        self.assertEqual(item["status"],"CANDIDATE")
        self.assertEqual(item["target"]["source_sha256"],self.pin)
        self.assertEqual(out["coordinate_basis"],"owner_local_not_world")

    def test_does_not_reassign_raw_text_to_title(self):
        out=self.run_q("图签", handles=["B"])
        self.assertEqual(out["checks"][0]["status"],"UNKNOWN")
        self.assertEqual(out["checks"][0]["items"],[])
        self.assertEqual(out["checks"][0]["reason"],"not_located_or_outside_scope")

    def test_door_wall_quantity_compliance_pending(self):
        out=self.run_q("请查门洞净宽、墙厚、工程量和消防合规")
        self.assertEqual(out["planned_intents"],["clear_width","opening","wall","quantity","compliance"])
        self.assertTrue(all(c["status"]=="UNKNOWN" for c in out["checks"]))
        self.assertFalse(out["may_count"])

    def test_reused_sha_validates_before_reader(self):
        wrong=self.run_q("文字",calls=0,source_sha256="1"*64)
        self.assertEqual(wrong["reason"],"source_pin_required_or_changed")
        ok=self.run_q("文字",source_sha256=self.pin)
        self.assertEqual(ok["pin_basis"],"previously_supplied")

    def test_literal_anchor_filter_not_broad_fallback(self):
        out=self.run_q("看 handle FF9 的文字")
        self.assertEqual(out["unbound_handles"],{"FF9":"target_not_located_in_scope"})
        self.assertEqual(out["checks"][0]["items"],[])

    def test_same_handle_in_two_instances_is_unbound(self):
        self.raw["blocks"].append(dict(id="AA",role="definition",xref=False))
        self.raw["records"][0]["owner"]="AA"
        self.raw["records"].extend([self.row("F", "INSERT", child="AA"),
                                    self.row("11","INSERT",child="AA")])
        out=self.run_q("文字",handles=["B"],include_text=True)
        self.assertEqual(out["unbound_handles"]["B"],"ambiguous_handle_multiple_instances")
        self.assertEqual(out["checks"][0]["items"],[])

    def test_explicit_ordinary_separate_from_tch(self):
        self.raw["mode"]="ordinary"
        self.raw["records"].append(self.row("F","TEXT",dict(text="ordinary",xyz=[1,2,0],height=3,scale=1)))
        out=self.run_q("读普通 TEXT")
        self.assertEqual(out["scope"],"ordinary")
        self.assertEqual([v["target"]["class"] for v in out["checks"][0]["items"]],["TEXT"])

    def test_shared_budget_reports_omitted(self):
        out=self.run_q("核图名和说明",max_items=1)
        self.assertEqual(out["total_preview_items"],1)
        self.assertEqual(out["checks"][1]["omitted_by_preview"],1)
        self.assertEqual(out["checks"][1]["reason"],"preview_budget_exhausted")

    def test_default_general_request_inventory_only(self):
        out=self.run_q("帮我审一下这张")
        self.assertEqual(out["status"],"INVENTORY_ONLY")
        self.assertNotIn("evidence",out["checks"][0]["items"][0])

    def test_invalid_requests_do_not_open_reader(self):
        for question,params in [("",{}),("x"*601,{}),("\0",{}),("审",{"max_items":True}),
                                ("审",{"handles":["A","A"]}),("审",{"include_text":"yes"})]:
            with self.subTest(question=question[:10],params=params):
                out=self.run_q(question,calls=0,**params)
                self.assertEqual(out["status"],"UNKNOWN")
                self.assertNotIn("checks",out)

    def test_reader_unavailable_keeps_actionable_audit_identity(self):
        with patch.object(q.dwg,"_reader",side_effect=q.Gap("reader_not_built")):
            out=q.review(self.drawing,"看门洞")
        self.assertEqual(out["reason"],"reader_not_built")
        self.assertEqual(out["planned_intents"],["opening"])
        self.assertEqual(out["source_sha256"],self.pin)
        self.assertNotIn(str(self.drawing),json.dumps(out))


if __name__=="__main__":
    unittest.main()
