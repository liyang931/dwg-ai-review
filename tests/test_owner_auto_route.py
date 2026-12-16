"""Default intake behavior through the real CLI and actual stdio transport."""
import asyncio
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "examples/owner_review")]
from make_demo import build, save_case
from owner_review import review

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
except ImportError:
    ClientSession = None


class AutoTrack(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.org, self.root = Path(folder.name), Path(folder.name) / "body"
        self.case, self.pin = build(self.root)

    def test_unregistered_xlsx_is_not_read_even_if_file_exists(self):
        del self.case["boq"]
        pin = save_case(self.root, self.case)
        self.assertTrue((self.root / "existing-boq.xlsx").exists())
        with patch("owner_review.read_xlsx", side_effect=AssertionError("unexpected workbook read")):
            report = review(self.root, "case.json", pin=pin)
        self.assertEqual((report["requested_track"], report["track"], report["route_reason"]),
                         ("auto", "drawing", "no_boq_registered"))
        self.assertEqual(report["boq"]["status"], "NOT_RUN")
        self.assertEqual(report["drawing"]["counts"]["CONFIRMED"], 1)

    def test_bad_case_cannot_create_confirmed_results(self):
        report = review(self.root, "case.json", pin="0" * 64)
        self.assertEqual(report["drawing"]["findings"][0]["reason"], "case_pin_mismatch")
        self.assertEqual(report["boq"]["status"], "NOT_RUN")

    def test_drawings_with_malformed_workbook_metadata_still_run(self):
        self.case["boq"] = {}
        report = review(self.root, "case.json", pin=save_case(self.root, self.case))
        self.assertEqual(report["track"], "both")
        self.assertEqual(report["drawing"]["counts"]["CONFIRMED"], 1)
        self.assertEqual(report["boq"]["findings"][0]["kind"], "BOQ_INTAKE_PENDING")

    @unittest.skipUnless(ClientSession is not None, "stdio dependency unavailable")
    def test_three_default_routes_cli_and_stdio_are_equal(self):
        async def one(pin):
            srv = StdioServerParameters(command=sys.executable, args=[
                str(ROOT / "mcp_server/server.py"), "--project-root", str(self.root),
                "--owner-review-pin", pin],
                cwd=str(ROOT))
            async with stdio_client(srv) as (rd, wr):
                async with ClientSession(rd, wr) as sess:
                    receipt = await sess.initialize()
                    msg = await sess.call_tool("review_owner_package", {"case": "case.json"})
                    self.assertFalse(msg.isError)
                    self.assertIn(receipt.protocolVersion, ("2025-11-25", "2025-06-18", "2025-03-26"))
                    return msg.structuredContent

        book = self.case["boq"].copy()
        for meta, expected in ((None, "drawing"), (book, "both"),
                               ({**book, "issue": "WRONG-ISSUE"}, "both")):
            with self.subTest(book=meta):
                self.case["boq"] = meta
                pin = save_case(self.root, self.case)
                mcp = asyncio.run(one(pin))
                cli = json.loads(subprocess.check_output([
                    sys.executable, str(ROOT / "scripts/review_cli.py"), "owner", "--project-root",
                    str(self.root), "--pin", pin, "case.json"], encoding="utf-8"))
                self.assertEqual(cli, mcp)
                self.assertEqual((mcp["requested_track"], mcp["track"]), ("auto", expected))
                self.assertEqual(mcp["drawing"]["counts"]["CONFIRMED"], 1)
                if meta is None:
                    self.assertEqual(mcp["boq"]["status"], "NOT_RUN")
                elif meta.get("issue") != self.case["issue"]:
                    self.assertEqual(mcp["boq"]["counts"]["CONFIRMED"], 0)
                    self.assertEqual(mcp["boq"]["findings"][0]["kind"], "BOQ_ISSUE_NOT_SAME")
                else:
                    self.assertEqual(mcp["boq"]["counts"]["CONFIRMED"], 6)


if __name__ == "__main__":
    unittest.main()
