"""Synthetic DXF and real stdio protocol tests, no project data."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ezdxf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mcp_server"))
import adapter

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    HAS_MCP = True
except ImportError:
    HAS_MCP = False


def fixture(root):
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4
    doc.layers.new("WALL")
    m = doc.modelspace()
    m.add_line((0,0), (1000,0), dxfattribs={"layer":"WALL"})
    m.add_line((1900,0), (3000,0), dxfattribs={"layer":"WALL"})
    doc.saveas(root / "width.dxf")


class TestAdapter(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        fixture(self.root)
        self.env = patch.dict(os.environ, {"DWG_REVIEW_ROOT":str(self.root)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_allowed_drawing(self):
        self.assertEqual(adapter.resolve_drawing("width.dxf"),
                         (self.root / "width.dxf").resolve())

    def test_absolute_denied(self):
        with self.assertRaises(ValueError):
            adapter.resolve_drawing(str(self.root / "width.dxf"))

    def test_parent_denied(self):
        with self.assertRaises(ValueError):
            adapter.resolve_drawing("../width.dxf")

    def test_non_dxf_denied(self):
        with self.assertRaises(ValueError):
            adapter.resolve_drawing("secret.txt")

    def test_missing_root_denied(self):
        with patch.dict(os.environ, {"DWG_REVIEW_ROOT":""}):
            self.assertEqual(adapter.width("width.dxf",900,"WALL")["screening_status"],
                             "UNKNOWN")

    def test_external_symlink_denied(self):
        with tempfile.TemporaryDirectory() as outside:
            fixture(Path(outside))
            try:
                (self.root / "escape.dxf").symlink_to(Path(outside) / "width.dxf")
            except OSError:
                self.skipTest("symlinks unavailable")
            with self.assertRaises(ValueError):
                adapter.resolve_drawing("escape.dxf")

    def test_width_delegates_but_never_certifies(self):
        result = adapter.width("width.dxf",900,"WALL")
        self.assertEqual(result["screening_status"], "NO_FLAG")
        self.assertEqual(result["compliance_status"], "UNKNOWN")
        self.assertNotIn("passed", result["details"])

    def test_width_flag(self):
        result = adapter.width("width.dxf",950,"WALL")
        self.assertEqual(result["screening_status"], "FLAG")
        self.assertEqual(result["compliance_status"], "UNKNOWN")

    def test_invalid_threshold(self):
        self.assertEqual(adapter.width("width.dxf",float("nan"),"WALL")["screening_status"],
                         "UNKNOWN")

    def test_inspection(self):
        result = adapter.inspect("width.dxf")
        self.assertEqual(result["input_quality"]["details"]["insunits"],4)
        self.assertEqual(result["compliance_status"],"UNKNOWN")

    def test_rule_lookup(self):
        result = adapter.search("FIRE-014",5)
        self.assertEqual(result["status"],"CANDIDATES_ONLY")
        self.assertTrue(result["requires_original_source_review"])
        self.assertEqual(result["candidates"][0]["rule_id"],"FIRE-014")

    def test_options_cannot_be_injected(self):
        result = adapter.search("--rules=/tmp/private.jsonl",5)
        self.assertIn(result["status"],("UNKNOWN","CANDIDATES_ONLY"))
        self.assertNotIn("private.jsonl",json.dumps(result))

    def test_coverage_cannot_resolve_screening(self):
        report = adapter.coverage(["a","b"], {"a":{"screening_status":"NO_FLAG",
                                                    "status":"COMPLIANT"}})
        self.assertEqual(report["counts"]["UNKNOWN"],1)
        self.assertEqual(report["counts"]["COMPLIANT"],0)
        self.assertEqual(report["not_executed"],1)


@unittest.skipUnless(HAS_MCP, "optional MCP SDK not installed")
class TestMCPProtocol(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_handshake_and_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture(Path(tmp))
            params = StdioServerParameters(command=sys.executable,
                args=[str(ROOT/"mcp_server"/"server.py")],
                env={"DWG_REVIEW_ROOT":tmp})
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    listed = await session.list_tools()
                    self.assertEqual({t.name for t in listed.tools},
                        {"inspect_dxf","screen_clear_width","screen_egress",
                         "search_rules","summarize_screenings","screen_design_relations"})
                    for tool in listed.tools:
                        self.assertIsNotNone(tool.annotations)
                        self.assertTrue(tool.annotations.readOnlyHint)
                        self.assertFalse(tool.annotations.destructiveHint)
                        self.assertFalse(tool.annotations.openWorldHint)
                    result = await session.call_tool("screen_clear_width",
                        arguments={"drawing":"width.dxf","min_width_mm":900})
                    self.assertFalse(result.isError)
                    data = result.structuredContent
                    if data is None:
                        data = json.loads(result.content[0].text)
                    self.assertEqual(data["screening_status"],"NO_FLAG")
                    self.assertEqual(data["compliance_status"],"UNKNOWN")
                    denied = await session.call_tool("screen_clear_width",
                        arguments={"drawing":"../width.dxf","min_width_mm":900})
                    self.assertFalse(denied.isError)
                    value = denied.structuredContent
                    if value is None:
                        value = json.loads(denied.content[0].text)
                    self.assertEqual(value["screening_status"],"UNKNOWN")
