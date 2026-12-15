"""语义预分类与语义统计脚本的测试（unittest）。

覆盖 semantic.py 的角色映射（函数级）与 check_semantics.py 的
命令行输出（subprocess 真实运行脚本，断言退出码与关键输出），
不伪造输出。

夹具由 setUpModule 调用 tests/make_test_dxf_v3.py 重新生成，
保证测试不依赖手工准备的文件；不改动已有的 make_test_dxf.py
及其夹具。

运行方式（仓库根目录）：
    .venv/bin/python -m unittest tests.test_semantics -v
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

sys.path.insert(0, str(SCRIPTS))

from semantic import (  # noqa: E402
    DEFAULT_CONFIG,
    classify_drawing,
    classify_entity,
    load_roles_config,
    unknown_layer_names,
)

# semantics.dxf 的期望角色统计（11 个模型空间实体）。
EXPECTED_COUNTS = {
    "防火墙": 2,
    "普通墙": 3,
    "疏散门": 2,
    "普通门": 1,
    "洁净隔墙": 1,
    "未知": 2,
}


def run_script(script, *args):
    """运行一个检查脚本，返回 (退出码, stdout, stderr)。"""
    proc = subprocess.run(
        [str(PY), str(SCRIPTS / script), *[str(a) for a in args]],
        capture_output=True,
        text=True,
        timeout=120,
    )
    return proc.returncode, proc.stdout, proc.stderr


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


class TestClassifyEntity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.roles = load_roles_config(DEFAULT_CONFIG)
        cls.doc = ezdxf.readfile(FIXTURES / "semantics.dxf")
        cls.entities = list(cls.doc.modelspace())

    def test_firewall_layer_before_wall(self):
        # A-FIREWALL 含 WALL，防火墙规则须先于普通墙命中
        entity = self.entities[0]
        self.assertEqual(entity.dxf.layer, "A-FIREWALL")
        self.assertEqual(classify_entity(entity, self.roles), "防火墙")

    def test_clean_wall_before_wall(self):
        # A-CLEAN-WALL 含 WALL，洁净隔墙规则须先于普通墙命中
        entity = self.entities[5]
        self.assertEqual(entity.dxf.layer, "A-CLEAN-WALL")
        self.assertEqual(classify_entity(entity, self.roles), "洁净隔墙")

    def test_block_name_beats_layer(self):
        # EXIT-DOOR 块落在 A-DOOR 图层上，块名优先，判疏散门而非普通门
        entity = self.entities[7]
        self.assertEqual(entity.dxftype(), "INSERT")
        self.assertEqual(entity.dxf.name, "EXIT-DOOR")
        self.assertEqual(entity.dxf.layer, "A-DOOR")
        self.assertEqual(classify_entity(entity, self.roles), "疏散门")

    def test_unknown_default(self):
        # 匹配不到一律判“未知”，不许猜
        self.assertEqual(classify_entity(self.entities[9], self.roles), "未知")
        self.assertEqual(self.entities[9].dxf.layer, "XYZ_RANDOM")
        self.assertEqual(classify_entity(self.entities[10], self.roles), "未知")
        self.assertEqual(self.entities[10].dxf.layer, "0")

    def test_classify_drawing_counts(self):
        self.assertEqual(classify_drawing(self.doc, self.roles),
                         EXPECTED_COUNTS)

    def test_unknown_layer_names(self):
        self.assertEqual(
            unknown_layer_names(self.doc, self.roles),
            ["0", "XYZ_RANDOM"],
        )


class TestCheckSemanticsCli(unittest.TestCase):
    def test_exit_zero_with_warnings(self):
        # 只报告、不判死刑：有警告仍退出码 0
        code, out, _ = run_script(
            "check_semantics.py", FIXTURES / "semantics.dxf"
        )
        self.assertEqual(code, 0)
        self.assertIn("防火墙：2", out)
        self.assertIn("未知：2", out)
        self.assertIn("警告", out)
        self.assertIn("XYZ_RANDOM", out)
        self.assertIn("0 层", out)

    def test_json_counts(self):
        code, out, _ = run_script(
            "check_semantics.py", FIXTURES / "semantics.dxf", "--json"
        )
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertTrue(data["passed"])
        self.assertEqual(data["role_counts"], EXPECTED_COUNTS)
        self.assertEqual(data["unknown_count"], 2)
        self.assertEqual(data["unknown_layers"], ["0", "XYZ_RANDOM"])
        self.assertEqual(data["zero_layer_count"], 1)
        self.assertEqual(data["noncompliant_layers"], ["XYZ_RANDOM"])
        self.assertEqual(len(data["warnings"]), 3)

    def test_clean_drawing_no_warnings(self):
        code, out, _ = run_script(
            "check_semantics.py", FIXTURES / "semantics_ok.dxf"
        )
        self.assertEqual(code, 0)
        self.assertIn("普通墙：2", out)
        self.assertIn("未发现警告", out)

    def test_missing_file_exit_2(self):
        code, _, err = run_script(
            "check_semantics.py", FIXTURES / "不存在.dxf"
        )
        self.assertEqual(code, 2)
        self.assertIn("错误", err)


if __name__ == "__main__":
    unittest.main()
