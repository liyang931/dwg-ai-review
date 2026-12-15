"""生成 tests/fixtures/ 下的语义与门禁测试 DXF（v3）。

用途：
    用 ezdxf 生成语义预分类（semantic.py / check_semantics.py）与
    输入门禁（check_input_gates.py）的测试图纸，保证测试可重复运行、
    不依赖任何外部文件。本文件只生成 v3 夹具，不改动已有的
    make_test_dxf.py 及其夹具。

生成内容：
    semantics.dxf    防火墙图层 2 线、普通墙图层 3 线、洁净隔墙图层
                     1 线、普通门图层 1 线、疏散门块 EXIT-DOOR 插入
                     2 次（落在普通门图层上，块名优先）、未知图层
                     XYZ_RANDOM 1 线、0 层 1 线；共 11 个模型空间实体
    semantics_ok.dxf 仅普通墙图层 2 线（无未知实体、无图层违规）
    gates.dxf        INSUNITS=英寸（非毫米）、代理实体 1 个、
                     外部参照占位块 EXT-PLAN（flags=4、路径
                     external.dwg）插入 1 次、嵌套块 OUTER→MID→
                     INNER（最大嵌套 3 层）、重复图元 2 组（3 条
                     同几何直线，其中 1 条偏移 0.5mm；2 个同几何圆）、
                     模型空间 9 个实体、图纸空间 1 条线
    gates_mm.dxf     对照：单位毫米、无代理实体、无外部参照、
                     无重复图元、单层块插入 1 次、模型空间 3 个实体、
                     图纸空间 0 个实体

用法：
    python tests/make_test_dxf_v3.py --output-dir <temporary-directory>
"""

from pathlib import Path

import ezdxf

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def new_doc():
    """新建 DXF 文档，单位设为毫米。"""
    doc = ezdxf.new("R2010")
    doc.units = ezdxf.units.MM
    return doc


def make_semantics():
    doc = new_doc()
    for name in ("A-FIREWALL", "A-WALL", "A-CLEAN-WALL", "A-DOOR",
                 "XYZ_RANDOM"):
        doc.layers.new(name)
    # 疏散门块定义（块内画一个简单矩形）
    block = doc.blocks.new("EXIT-DOOR")
    block.add_lwpolyline(
        [(0, 0), (1000, 0), (1000, 2000), (0, 2000)], close=True
    )
    msp = doc.modelspace()
    # 防火墙：A-FIREWALL 图层 2 条线
    msp.add_line((0, 0), (5000, 0), dxfattribs={"layer": "A-FIREWALL"})
    msp.add_line((0, 1000), (5000, 1000), dxfattribs={"layer": "A-FIREWALL"})
    # 普通墙：A-WALL 图层 3 条线
    for y in (2000, 3000, 4000):
        msp.add_line((0, y), (5000, y), dxfattribs={"layer": "A-WALL"})
    # 洁净隔墙：A-CLEAN-WALL 图层 1 条线（“洁净”规则须先于“墙”命中）
    msp.add_line((0, 5000), (5000, 5000), dxfattribs={"layer": "A-CLEAN-WALL"})
    # 普通门：A-DOOR 图层 1 条线
    msp.add_line((0, 6000), (1000, 6000), dxfattribs={"layer": "A-DOOR"})
    # 疏散门：EXIT-DOOR 块在 A-DOOR 图层上插入 2 次（块名优先于图层名）
    msp.add_blockref("EXIT-DOOR", (2000, 6000), dxfattribs={"layer": "A-DOOR"})
    msp.add_blockref("EXIT-DOOR", (4000, 6000), dxfattribs={"layer": "A-DOOR"})
    # 未知：XYZ_RANDOM 图层 1 条线（无角色匹配，且不符合命名规则）
    msp.add_line((0, 7000), (1000, 7000), dxfattribs={"layer": "XYZ_RANDOM"})
    # 未知＋0 层违规：0 层 1 条线
    msp.add_line((0, 8000), (1000, 8000), dxfattribs={"layer": "0"})
    doc.saveas(FIXTURES / "semantics.dxf")


def make_semantics_ok():
    doc = new_doc()
    doc.layers.new("A-WALL")
    msp = doc.modelspace()
    msp.add_line((0, 0), (5000, 0), dxfattribs={"layer": "A-WALL"})
    msp.add_line((0, 1000), (5000, 1000), dxfattribs={"layer": "A-WALL"})
    doc.saveas(FIXTURES / "semantics_ok.dxf")


def make_gates():
    doc = ezdxf.new("R2010")
    doc.units = ezdxf.units.IN  # 非毫米单位：INSUNITS=1（英寸）
    doc.layers.new("A-WALL")
    doc.layers.new("A-DOOR")
    # 嵌套块：INNER（1 条线）→ MID（插入 INNER）→ OUTER（插入 MID）
    inner = doc.blocks.new("INNER")
    inner.add_line((0, 0), (1000, 0))
    mid = doc.blocks.new("MID")
    mid.add_blockref("INNER", (0, 0))
    outer = doc.blocks.new("OUTER")
    outer.add_blockref("MID", (0, 0))
    # 外部参照占位块：BLOCK flags 置 XREF 附着位（4），路径 external.dwg
    xref_block = doc.blocks.new("EXT-PLAN")
    xref_block.block.dxf.flags = 4
    xref_block.block.dxf.xref_path = "external.dwg"
    msp = doc.modelspace()
    wall = {"layer": "A-WALL"}
    # 1 条普通直线
    msp.add_line((0, 0), (5000, 0), dxfattribs=wall)
    # 重复图元组 1：3 条同几何直线（第 3 条偏移 0.5mm，容差 1mm 内判重）
    msp.add_line((10000, 0), (15000, 0), dxfattribs=wall)
    msp.add_line((10000, 0), (15000, 0), dxfattribs=wall)
    msp.add_line((10000, 0.5), (15000, 0.5), dxfattribs=wall)
    # 重复图元组 2：2 个同几何圆
    msp.add_circle((20000, 0), 500, dxfattribs=wall)
    msp.add_circle((20000, 0), 500, dxfattribs=wall)
    # 代理实体 1 个
    msp.new_entity("ACAD_PROXY_ENTITY", dxfattribs={"layer": "0"})
    # 嵌套块插入 1 次（OUTER→MID→INNER，最大嵌套 3 层）
    msp.add_blockref("OUTER", (30000, 0))
    # 外部参照插入 1 次
    msp.add_blockref("EXT-PLAN", (40000, 0))
    # 图纸空间 1 条线
    doc.paperspace().add_line((0, 0), (100, 0), dxfattribs=wall)
    doc.saveas(FIXTURES / "gates.dxf")


def make_gates_mm():
    doc = new_doc()
    doc.layers.new("A-WALL")
    # 单层块定义（无内嵌 INSERT）
    block = doc.blocks.new("DOOR-SIMPLE")
    block.add_lwpolyline(
        [(0, 0), (1000, 0), (1000, 2000), (0, 2000)], close=True
    )
    msp = doc.modelspace()
    wall = {"layer": "A-WALL"}
    msp.add_line((0, 0), (5000, 0), dxfattribs=wall)
    msp.add_line((0, 1000), (5000, 1000), dxfattribs=wall)
    msp.add_circle((10000, 0), 500, dxfattribs=wall)
    msp.add_blockref("DOOR-SIMPLE", (20000, 0))
    doc.saveas(FIXTURES / "gates_mm.dxf")


def main():
    import argparse
    global FIXTURES
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir",type=Path,required=True,
                        help="explicit directory for generated synthetic fixtures")
    FIXTURES = parser.parse_args().output_dir
    FIXTURES.mkdir(parents=True, exist_ok=True)
    make_semantics()
    make_semantics_ok()
    make_gates()
    make_gates_mm()
    print(f"v3 测试夹具已生成：{FIXTURES}")
    for name in ("semantics.dxf", "semantics_ok.dxf", "gates.dxf",
                 "gates_mm.dxf"):
        print(f"  {name}")


if __name__ == "__main__":
    main()
