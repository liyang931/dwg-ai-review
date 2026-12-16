"""Synthetic fixtures only: real stdio -> exported locator page."""
import asyncio
from collections import Counter
from copy import deepcopy
from html.parser import HTMLParser
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "examples/owner_review")]
from make_demo import build, save_case
from owner_evidence_page import EvidencePageError, render_evidence_page
from owner_review import review

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
except ImportError:
    ClientSession = None


class Markup(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.ids, self.links, self.tags = [], [], []
        self.feed(page)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, attrs))
        for k, v in attrs:
            if k == "id":
                self.ids.append(v)
            if k == "href":
                self.links.append(v)


class TestOwnerEvidencePage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "synthetic"
        self.case, self.pin = build(self.root)

    def result(self, **kw):
        p = {"pin": self.pin}
        p.update(kw)
        return review(self.root, "case.json", **p)

    def issue(self, value):
        self.case["boq"]["issue"] = value
        self.pin = save_case(self.root, self.case)

    def test_clickable_positions_are_local_unique_and_same_source(self):
        r = self.result()
        html = render_evidence_page(r)
        m = Markup(html)
        self.assertGreater(len(m.links), 15)
        self.assertEqual(len(set(m.ids)), len(m.ids))
        self.assertTrue(all(link.startswith("#") and link[1:] in m.ids for link in m.links))
        a = r["drawing"]["findings"][0]
        self.assertEqual((a["object"], a["canonical_values"]), ("AC-02", ["37000", "45000"]))
        for i, e in enumerate(a["evidence"], 1):
            source = html.split(f'id="drawing-f1-e{i}"', 1)[1].split("</section>", 1)[0]
            for value in (e["drawing"], e["floor"], e["axes"], e["sha256"], e["handle"],
                          a["canonical_values"][i-1] + " W"):
                self.assertIn(value, source)
        b, = [f for f in r["boq"]["findings"] if f["kind"] == "BOQ_QUANTITY_DIFFERENCE"]
        row = b["evidence"][-1]
        self.assertIn(row["sheet"], html)
        self.assertIn(row["cells"]["quantity"], html)
        self.assertIn("图减清单 2 台", html)

    def test_wrong_issuance_keeps_drawing_pins_and_no_workbook_positions(self):
        self.issue("SYNTHETIC-OLDER")
        r = self.result()
        html = render_evidence_page(r)
        drawing, boq = html.split('id="boq"', 1)
        self.assertIn("AC-02", drawing)
        self.assertIn("SYNTHETIC-OLDER", boq)
        self.assertIn("未读错版工作簿的行", boq)
        self.assertNotIn("清单行定位", boq)
        self.assertNotIn("D2", boq)

    def test_drawing_only_does_not_claim_zero_omissions(self):
        html = render_evidence_page(self.result(track="drawing"))
        boq = html.split('id="boq"', 1)[1]
        self.assertIn("未运行清单对图，不代表没有漏项", boq)
        self.assertNotIn("· 已证差异", boq)

    def test_opaque_native_source_is_not_a_link_to_an_invented_object(self):
        r = self.result()
        html = render_evidence_page(r)
        index = next(i for i, f in enumerate(r["boq"]["findings"], 1)
                     if f["kind"] == "DRAWING_QUANTITY_SOURCE_PENDING")
        panel = html.split(f'id="boq-f{index}-e1"', 1)[1].split("</section>", 1)[0]
        self.assertIn("登记来源（对象或行未定位）", panel)
        self.assertIn("D-NATIVE-UNREADABLE.dwg", panel)
        for unsupported in ("句柄", "图面坐标", "定位源 SHA-256"):
            self.assertNotIn(unsupported, panel)

    def test_pending_input_is_visible_and_never_positive(self):
        page = render_evidence_page(self.result(pin="0"*64))
        self.assertIn("当前案例与独立保留的摘要不符", page)
        self.assertNotIn("1 · 已证差异", page)
        self.assertIn("没有已核的独立发行摘要", page)

    def test_free_text_not_rendered_and_no_active_or_external_attributes(self):
        r = self.result()
        f = r["drawing"]["findings"][0]
        f["object"] = "样例 <b>文字</b> & 非HTML"
        f["evidence"][0]["raw"] = "RAW_DATA_NOT_ON_PAGE"
        f["evidence"][0]["file"] = "/unverified/system-path/private/A-ELECTRICAL.dxf"
        r["boq"]["findings"][2]["evidence"][-1]["feature"] = "FEATURE_NOT_ON_PAGE"
        html = render_evidence_page(r)
        self.assertIn("样例 &lt;b&gt;文字&lt;/b&gt; &amp; 非HTML", html)
        self.assertNotIn("RAW_DATA_NOT_ON_PAGE", html)
        self.assertNotIn("FEATURE_NOT_ON_PAGE", html)
        self.assertNotIn("/unverified/system-path", html)
        active = {"img", "script", "form", "iframe", "link", "base", "embed", "object", "svg", "video", "audio"}
        for tag, attrs in Markup(html).tags:
            self.assertNotIn(tag, active)
            for k, v in attrs:
                self.assertFalse(k.startswith("on") or k in {"src", "srcset", "action", "style", "ping"})
                if k == "href":
                    self.assertTrue(v.startswith("#"))
        self.assertNotIn("@import", html)
        self.assertNotIn("url(", html)

    def test_missing_real_locators_or_contradicted_pin_fails_closed(self):
        r = self.result()
        altered = deepcopy(r)
        del altered["drawing"]["findings"][0]["evidence"][0]["handle"]
        with self.assertRaisesRegex(EvidencePageError, "two_source_positions"):
            render_evidence_page(altered)
        altered = deepcopy(r)
        altered["intake_error"] = "case_pin_mismatch"
        with self.assertRaisesRegex(EvidencePageError, "independent_pin_required"):
            render_evidence_page(altered)
        altered = deepcopy(r)
        altered["boq"]["findings"][0]["evidence"].pop()
        with self.assertRaisesRegex(EvidencePageError, "two_sheet_rows"):
            render_evidence_page(altered)

    def test_case_counts_and_parts_arent_silently_changed(self):
        r = self.result()
        r["drawing"]["counts"]["MATCHED"] = 2
        with self.assertRaisesRegex(EvidencePageError, "inconsistent_result_counts"):
            render_evidence_page(r)

    @unittest.skipUnless(ClientSession is not None, "stdio dependency missing")
    def test_real_stdio_result_matches_cli_page_both_default_and_blocked(self):
        async def rpc(pin):
            srv = StdioServerParameters(command=sys.executable, args=[
                str(ROOT / "mcp_server/server.py"), "--project-root", str(self.root),
                "--owner-review-pin", pin], cwd=str(ROOT))
            async with stdio_client(srv) as (rd, wr):
                async with ClientSession(rd, wr) as client:
                    init = await client.initialize()
                    got = await client.call_tool("review_owner_package", {"case": "case.json"})
                    self.assertFalse(got.isError)
                    self.assertTrue(init.protocolVersion)
                    return got.structuredContent

        good = self.case["boq"].copy()
        for case, expected in ((None, "drawing"), (good, "both"),
                               ({**good, "issue": "SYNTHETIC-OLDER"}, "both")):
            with self.subTest(case=case):
                self.case["boq"] = case
                self.pin = save_case(self.root, self.case)
                r = asyncio.run(rpc(self.pin))
                self.assertEqual(r["track"], expected)
                page = render_evidence_page(r)
                cli_same = subprocess.check_output([sys.executable, str(ROOT / "scripts/review_cli.py"),
                    "owner", "--format", "evidence-html", "--project-root", str(self.root),
                    "--pin", self.pin, "case.json"], cwd=ROOT)
                exported = subprocess.check_output([sys.executable, str(ROOT / "scripts/owner_evidence_page.py")],
                    input=json.dumps(r, ensure_ascii=False).encode("utf-8"), cwd=ROOT)
                self.assertEqual(page.encode("utf-8"), cli_same)
                self.assertEqual(cli_same, exported)


if __name__ == "__main__":
    unittest.main()
