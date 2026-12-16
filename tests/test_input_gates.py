"""输入门禁脚本的测试（unittest）。

覆盖 check_input_gates.py 的六项检查（subprocess 真实运行脚本，
断言退出码与 JSON 关键字段），不伪造输出。

夹具由 setUpModule 调用 tests/make_test_dxf_v3.py 重新生成，
保证测试不依赖手工准备的文件；不改动已有的 make_test_dxf.py
及其夹具。

运行方式（仓库根目录）：
    .venv/bin/python -m unittest tests.test_input_gates -v
"""

import json
import subprocess
import tempfile
import sys
import unittest
from pathlib import Path

import ezdxf

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
FIXTURES = None
_fixture_temp = None
PY = sys.executable


def run_script(script, *args):
    """运行一个检查脚本，返回 (退出码, stdout, stderr)。"""
    proc = subprocess.run(
        [str(PY), str(SCRIPTS / script), *[str(a) for a in args]],
        capture_output=True,
        text=True,
        timeout=120,
    )
    return proc.returncode, proc.stdout, proc.stderr


def run_gates_json(*args):
    """运行 check_input_gates.py 并解析 JSON 输出，返回 (退出码, dict)。"""
    code, out, _ = run_script("check_input_gates.py", *args, "--json")
    return code, json.loads(out)


def setUpModule():
    """生成 v3 测试夹具；生成失败则整个测试模块失败。"""
    global FIXTURES, _fixture_temp
    _fixture_temp = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(_fixture_temp.cleanup)
    FIXTURES = Path(_fixture_temp.name)
    proc = subprocess.run(
        [str(PY), str(ROOT / "tests" / "make_test_dxf_v3.py"), "--output-dir", str(FIXTURES)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"生成 v3 测试夹具失败：\n{proc.stdout}\n{proc.stderr}")


class TestInputGates(unittest.TestCase):
    def test_insunits_inches_warned(self):
        code, data = run_gates_json(FIXTURES / "gates.dxf")
        self.assertEqual(code, 0)
        self.assertEqual(data["insunits"], 1)
        self.assertEqual(data["unit_name"], "英寸")
        self.assertTrue(any("单位不是毫米" in w for w in data["warnings"]))

    def test_proxy_entity_count(self):
        _, data = run_gates_json(FIXTURES / "gates.dxf")
        self.assertEqual(data["proxy_entities"], 1)

    def test_xref_blocks_and_inserts(self):
        _, data = run_gates_json(FIXTURES / "gates.dxf")
        self.assertEqual(
            data["xref_blocks"],
            [{"name": "EXT-PLAN", "path": "external.dwg"}],
        )
        self.assertEqual(data["xref_inserts"], 1)

    def test_nesting_depth(self):
        # OUTER→MID→INNER，模型空间 INSERT 计 1 层，共 3 层
        _, data = run_gates_json(FIXTURES / "gates.dxf")
        self.assertEqual(data["max_nesting_depth"], 3)
        self.assertEqual(data["deepest_block"], "OUTER")
        self.assertFalse(data["cyclic_block_reference"])

    def test_space_counts(self):
        _, data = run_gates_json(FIXTURES / "gates.dxf")
        self.assertEqual(data["modelspace_entities"], 9)
        self.assertEqual(data["paperspace_entities"], 1)

    def test_non_active_paper_layout_is_counted(self):
        with tempfile.TemporaryDirectory() as tmp:
            drawing = Path(tmp) / "layouts.dxf"
            doc = ezdxf.new()
            doc.paperspace().add_point((0, 0))
            detail = doc.layouts.new("Detail")
            detail.add_point((1, 1))
            detail.add_point((2, 2))
            doc.saveas(drawing)
            code, result = run_gates_json(drawing, "--summary")
            self.assertEqual(code, 0)
            self.assertEqual(result["modelspace_entities"], 0)
            self.assertEqual(result["paperspace_entities"], 3)
            self.assertIn({"layout": "Detail", "entity_count": 2}, result["paper_layouts"])

    def test_duplicates_default_tolerance(self):
        # 默认容差 1mm：3 条同几何直线为 1 组（多余 2），2 个同几何圆为
        # 1 组（多余 1），共 2 组、多余 3 个实体
        _, data = run_gates_json(FIXTURES / "gates.dxf")
        self.assertEqual(len(data["duplicate_groups"]), 2)
        self.assertEqual(data["duplicate_extra"], 3)
        by_type = {g["type"]: g["count"] for g in data["duplicate_groups"]}
        self.assertEqual(by_type, {"LINE": 3, "CIRCLE": 2})

    def test_duplicates_tight_tolerance(self):
        # 容差 0.1mm：偏移 0.5mm 的直线不再判重，直线组只剩 2 条
        _, data = run_gates_json(
            FIXTURES / "gates.dxf", "--tolerance", "0.1"
        )
        self.assertEqual(len(data["duplicate_groups"]), 2)
        self.assertEqual(data["duplicate_extra"], 2)

    def test_exit_zero_always(self):
        # 只报告、不判死刑：多项警告仍退出码 0
        code, out, _ = run_script(
            "check_input_gates.py", FIXTURES / "gates.dxf"
        )
        self.assertEqual(code, 0)
        self.assertIn("INSUNITS=1", out)
        self.assertIn("代理实体：1", out)
        self.assertIn("最大 3 层", out)
        self.assertIn("警告", out)

    def test_clean_drawing_no_warnings(self):
        code, data = run_gates_json(FIXTURES / "gates_mm.dxf")
        self.assertEqual(code, 0)
        self.assertTrue(data["passed"])
        self.assertEqual(data["insunits"], 4)
        self.assertEqual(data["unit_name"], "毫米")
        self.assertEqual(data["xref_blocks"], [])
        self.assertEqual(data["xref_inserts"], 0)
        self.assertEqual(data["proxy_entities"], 0)
        self.assertEqual(data["max_nesting_depth"], 1)
        self.assertEqual(data["modelspace_entities"], 4)
        self.assertEqual(data["paperspace_entities"], 0)
        self.assertEqual(data["duplicate_groups"], [])
        self.assertEqual(data["duplicate_extra"], 0)
        self.assertEqual(data["warnings"], [])

    def test_missing_file_exit_2(self):
        code, _, err = run_script(
            "check_input_gates.py", FIXTURES / "不存在.dxf"
        )
        self.assertEqual(code, 2)
        self.assertIn("错误", err)


if __name__ == "__main__":
    unittest.main()
