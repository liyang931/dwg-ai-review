"""Synthetic DXF and real stdio protocol tests, no project data."""
import json
import os
import subprocess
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
    e = ezdxf.new("R2010")
    e.header["$INSUNITS"] = 4
    e.layers.new("ROOM")
    e.layers.new("EXIT")
    e.modelspace().add_lwpolyline([(0,0),(10000,0),(10000,10000),(0,10000)],
                                  close=True,dxfattribs={"layer":"ROOM"})
    e.modelspace().add_point((0,0),dxfattribs={"layer":"EXIT"})
    e.saveas(root / "egress.dxf")


class TestAdapter(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        fixture(self.root)
        self.env = patch.dict(os.environ, {"DWG_REVIEW_ROOT":str(self.root)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_checker_child_gets_eof(self):
        script = self.root / "eof.py"
        script.write_text("import sys, json\nprint(json.dumps({'eof': sys.stdin.read() == ''}))\n",
                          encoding="utf-8")
        result, code, error = adapter.run_json(script, [])
        self.assertEqual((result, code, error), ({"eof":True},0,None))

    def test_checker_timeout_diagnostic(self):
        with patch("adapter.subprocess.run",side_effect=subprocess.TimeoutExpired("checker",45)):
            self.assertEqual(adapter.run_json("checker",[]),(None,None,"checker_timeout"))

    def test_checker_launch_diagnostic(self):
        with patch("adapter.subprocess.run",side_effect=OSError("launch")):
            self.assertEqual(adapter.run_json("checker",[]),(None,None,"checker_start_failed"))

    def test_checker_parse_diagnostic(self):
        with patch("adapter.subprocess.run",return_value=subprocess.CompletedProcess([],0,b"not json",b"")):
            self.assertEqual(adapter.run_json("checker",[]),(None,0,"no_structured_result"))

    def test_checker_uses_utf8_despite_inherited_stdout_encoding(self):
        script = self.root / "unicode.py"
        script.write_text('import json\nprint(json.dumps({"name": "图纸"}, ensure_ascii=False))\n',
                          encoding="utf-8")
        with patch.dict(os.environ, {"PYTHONUTF8": "0", "PYTHONIOENCODING": "cp1252"}):
            self.assertEqual(adapter.run_json(script, []), ({"name": "图纸"}, 0, None))
        result = subprocess.CompletedProcess([], 0, '{"name":"图纸"}'.encode("utf-8-sig"), b"")
        with patch("adapter.subprocess.run", return_value=result):
            self.assertEqual(adapter.run_json(script, []), ({"name": "图纸"}, 0, None))

    def test_undecodable_cad_annotation_diagnostic(self):
        result = subprocess.CompletedProcess([], 0, b'{"text":"\\udcd0"}', b"")
        with patch("adapter.subprocess.run", return_value=result):
            self.assertEqual(adapter.run_json("checker", []),
                             (None, 0, "checker_report_contains_undecodable_text"))

    def test_explicit_missing_identity(self):
        result=adapter.search("GB 55037-2022 第2.2.5条",5)
        self.assertEqual(result["status"],"NO_EXACT_MATCH")
        self.assertEqual(result["candidates"],[])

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
                args=[str(ROOT/"mcp_server"/"server.py"), "--project-root", tmp],
                env={"DWG_REVIEW_ROOT": str(Path(tmp) / "invalid-inherited-root")})
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    listed = await session.list_tools()
                    self.assertEqual({t.name for t in listed.tools},
                        {"inspect_dxf","screen_clear_width","screen_egress",
                         "search_rules","summarize_screenings","screen_design_relations","inspect_title_blocks",
                         "screen_quantities"})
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

                    async def invoke(name, arguments):
                        result = await session.call_tool(name, arguments=arguments)
                        self.assertFalse(result.isError)
                        return result.structuredContent if result.structuredContent is not None else json.loads(result.content[0].text)

                    title = await invoke("inspect_title_blocks", {"drawing":"width.dxf"})
                    self.assertEqual(title["screening_status"],"UNKNOWN")
                    self.assertEqual(title["details"]["files"][0]["candidate_count"],0)
                    self.assertEqual(title["details"]["issues"],[])
                    bad_calibration = await invoke("inspect_title_blocks", {
                        "drawing":"width.dxf","calibration":"../private.json"})
                    self.assertEqual(bad_calibration["screening_status"],"UNKNOWN")
                    self.assertEqual(bad_calibration["reason"],"drawing_or_calibration_unavailable")
                    inspected = await invoke("inspect_dxf", {"drawing":"width.dxf"})
                    self.assertEqual(inspected["input_quality"]["details"]["insunits"],4)
                    self.assertIn("details",inspected["semantics"])
                    self.assertEqual(inspected["input_quality"]["details"]["xref_definition_count"], 0)
                    quantity = await invoke("screen_quantities", {
                        "drawing": "width.dxf", "profile": "../private.json"})
                    self.assertEqual(quantity["reason"], "drawing_profile_or_boq_unavailable")
                    egress = await invoke("screen_egress", {"drawing":"egress.dxf",
                        "category":"甲类","fire_rating":"一级","floors":"多层"})
                    self.assertEqual(egress["screening_status"],"NO_FLAG")
                    self.assertEqual(egress["compliance_status"],"UNKNOWN")
                    rules = await invoke("search_rules", {"query":"FIRE-014"})
                    self.assertEqual(rules["candidates"][0]["rule_id"],"FIRE-014")
                    missing = await invoke("search_rules", {"query":"GB 55037-2022 第2.2.5条"})
                    self.assertEqual(missing["status"],"NO_EXACT_MATCH")
                    coverage = await invoke("summarize_screenings", {"plan":["a","b"],
                        "screenings":{"a":{"screening_status":"NO_FLAG"}}})
                    self.assertEqual(coverage["counts"]["UNKNOWN"],1)
                    self.assertEqual(coverage["not_executed"],1)
                    relation = await invoke("screen_design_relations", {"package":{
                        "snapshot_id":"SYNTHETIC", "inventory_complete":True,
                        "drawings":[], "required_drawings":[{"drawing_id":"A1",
                        "requirement_locator":"synthetic brief"}], "references":[],
                        "observations":[]}})
                    self.assertEqual(relation["screening_status"],"FLAG")
                    self.assertEqual(relation["compliance_status"],"UNKNOWN")
