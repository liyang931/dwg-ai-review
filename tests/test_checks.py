"""检查脚本的端到端测试（unittest）。

每个脚本至少 2 个用例（通过情形与发现问题情形），全部用 subprocess
调 .venv/bin/python 真实运行脚本，断言退出码与关键输出字符串，
不伪造输出。

运行方式（仓库根目录）：
    .venv/bin/python -m unittest discover -s tests -v

夹具由 setUpModule 调用 tests/make_test_dxf.py 重新生成，
保证测试不依赖手工准备的文件。
"""

import json
import math
import subprocess
import tempfile
import sys
import unittest
from pathlib import Path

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


def setUpModule():
    """生成全部测试夹具；生成失败则整个测试模块失败。"""
    global FIXTURES, _fixture_temp
    _fixture_temp = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(_fixture_temp.cleanup)
    FIXTURES = Path(_fixture_temp.name)
    proc = subprocess.run(
        [str(PY), str(ROOT / "tests" / "make_test_dxf.py"), "--output-dir", str(FIXTURES)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"生成测试夹具失败：\n{proc.stdout}\n{proc.stderr}")


class TestTitleBlock(unittest.TestCase):
    def test_ok_all_fields_present(self):
        code, out, _ = run_script(
            "check_title_block.py", FIXTURES / "title_ok.dxf"
        )
        self.assertEqual(code, 0)
        self.assertIn("首层平面图", out)
        self.assertIn("JZ-001", out)
        self.assertIn("1:100", out)

    def test_same_number_different_scale(self):
        code, out, _ = run_script(
            "check_title_block.py",
            FIXTURES / "title_a.dxf",
            FIXTURES / "title_b.dxf",
        )
        self.assertEqual(code, 1)
        self.assertIn("JZ-002", out)
        self.assertIn("比例不一致", out)

    def test_missing_file_exit_2(self):
        code, _, err = run_script(
            "check_title_block.py", FIXTURES / "不存在.dxf"
        )
        self.assertEqual(code, 2)
        self.assertIn("错误", err)


class TestDoorSchedule(unittest.TestCase):
    def test_ok_counts_match(self):
        code, out, _ = run_script(
            "check_door_schedule.py",
            FIXTURES / "doors.dxf",
            FIXTURES / "schedule_ok.csv",
        )
        self.assertEqual(code, 0)
        self.assertIn("M1021", out)
        self.assertIn("全部通过", out)

    def test_bad_counts_mismatch(self):
        code, out, _ = run_script(
            "check_door_schedule.py",
            FIXTURES / "doors.dxf",
            FIXTURES / "schedule_bad.csv",
        )
        self.assertEqual(code, 1)
        self.assertIn("M0921", out)
        self.assertIn("数量不一致", out)

    def test_json_counts(self):
        code, out, _ = run_script(
            "check_door_schedule.py",
            FIXTURES / "doors.dxf",
            FIXTURES / "schedule_ok.csv",
            "--json",
        )
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(
            data["drawing_counts"], {"M1021": 3, "M0921": 2, "C1515": 4}
        )


class TestClearWidth(unittest.TestCase):
    def test_ok_default_min_width(self):
        code, out, _ = run_script("check_clear_width.py", FIXTURES / "width.dxf")
        self.assertEqual(code, 0)
        # 两处门洞实测 900mm 与 1000mm，走道 1500mm
        self.assertIn("900", out)
        self.assertIn("1000", out)
        self.assertIn("1500", out)
        # 输出必须写明量测方法与名义宽惯例说明
        self.assertIn("量测方法", out)
        self.assertIn("M + 两位数字", out)

    def test_strict_min_width_fails(self):
        code, out, _ = run_script(
            "check_clear_width.py",
            FIXTURES / "width.dxf",
            "--min-width",
            "1100",
        )
        self.assertEqual(code, 1)
        self.assertIn("小于最小净宽", out)

    def test_json_nominal_width(self):
        code, out, _ = run_script(
            "check_clear_width.py", FIXTURES / "width.dxf", "--json"
        )
        self.assertEqual(code, 0)
        data = json.loads(out)
        measured = sorted(d["measured_mm"] for d in data["doors"])
        self.assertEqual(measured, [900.0, 1000.0])
        nominal = sorted(
            d["nominal_mm"] for d in data["doors"] if d["nominal_mm"]
        )
        self.assertEqual(nominal, [900, 1000])
        self.assertEqual(
            [c["measured_mm"] for c in data["corridors"]], [1500.0]
        )


class TestEgressDistance(unittest.TestCase):
    def test_worst_value_numeric(self):
        # 30m x 20m 房间、出口在角上：最不利值 = sqrt(30000^2+20000^2) ≈ 36055mm
        code, out, _ = run_script(
            "check_egress_distance.py",
            FIXTURES / "egress.dxf",
            "--category",
            "丙类",
            "--fire-rating",
            "一级",
            "--floors",
            "多层",
            "--json",
        )
        self.assertEqual(code, 0)
        data = json.loads(out)
        expected = math.hypot(30000, 20000)
        self.assertAlmostEqual(data["overall_max_mm"], expected, delta=50)
        self.assertEqual(data["limit_m"], 60)

    def test_class_c_passes_class_a_fails(self):
        code, _, _ = run_script(
            "check_egress_distance.py",
            FIXTURES / "egress.dxf",
            "--category",
            "丙类",
            "--fire-rating",
            "一级",
            "--floors",
            "多层",
        )
        self.assertEqual(code, 0, "丙类/一级/多层限值 60m 应通过")
        code, out, _ = run_script(
            "check_egress_distance.py",
            FIXTURES / "egress.dxf",
            "--category",
            "甲类",
            "--fire-rating",
            "一级",
            "--floors",
            "多层",
        )
        self.assertEqual(code, 1, "甲类/一级/多层限值 25m 应报超限")
        self.assertIn("超限", out)

    def test_invalid_combination_exit_2(self):
        code, _, err = run_script(
            "check_egress_distance.py",
            FIXTURES / "egress.dxf",
            "--category",
            "甲类",
            "--fire-rating",
            "三级",
            "--floors",
            "单层",
        )
        self.assertEqual(code, 2)
        self.assertIn("合法组合", err)


class TestLayers(unittest.TestCase):
    def test_layers_issues(self):
        code, out, _ = run_script("check_layers.py", FIXTURES / "layers.dxf")
        self.assertEqual(code, 1)
        self.assertIn("XYZ_RANDOM", out)  # 命名不合规
        self.assertIn("0 层", out)  # 0 层上有实体
        self.assertIn("A-EMPTY", out)  # 空图层警告

    def test_layers_json(self):
        code, out, _ = run_script(
            "check_layers.py", FIXTURES / "layers.dxf", "--json"
        )
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertFalse(data["passed"])
        self.assertTrue(any("XYZ_RANDOM" in i for i in data["issues"]))
        self.assertTrue(any("A-EMPTY" in w for w in data["warnings"]))


if __name__ == "__main__":
    unittest.main()
