"""生成 tests/fixtures/ 下的测试 DXF 与 CSV。

用途：
    用 ezdxf 生成全部检查脚本共用的测试图纸，保证测试可重复运行、
    不依赖任何外部文件。

生成内容（单位均为毫米）：
    title_ok.dxf   图名 / 图号 / 比例齐全
    title_a.dxf    图号 JZ-002、比例 1:100
    title_b.dxf    图号 JZ-002、比例 1:50（与 title_a 同图号、比例不同）
    doors.dxf      图块 M1021 x3、M0921 x2、C1515 x4（先建块定义再插入）
    schedule_ok.csv  M1021,3 / M0921,2 / C1515,4（与图纸一致）
    schedule_bad.csv M0921 数量写 3（与图纸不一致）
    width.dxf      WALL 层共线墙段留 900mm 与 1000mm 缺口各一处，
                   缺口旁放 M1021 与 M0921 图块；
                   另两条平行墙线间距 1500mm、长 5000mm
    egress.dxf     ROOM 层 30000x20000mm 闭合矩形，
                   EXIT 层一个 POINT 在矩形一角 (0, 0)
    layers.dxf     图层 A-WALL 有实体、XYZ_RANDOM 有实体、
                   A-EMPTY 空图层、一个实体在 0 层

用法：
    python tests/make_test_dxf.py --output-dir <temporary-directory>
"""

import csv
import math
from pathlib import Path

import ezdxf

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def new_doc():
    """新建 DXF 文档，单位设为毫米。"""
    doc = ezdxf.new("R2010")
    doc.units = ezdxf.units.MM
    return doc


def make_title_ok():
    doc = new_doc()
    msp = doc.modelspace()
    msp.add_text("图名：首层平面图", dxfattribs={"height": 300})
    msp.add_text("图号：JZ-001", dxfattribs={"height": 300})
    msp.add_text("比例：1:100", dxfattribs={"height": 300})
    doc.saveas(FIXTURES / "title_ok.dxf")


def make_title_pair():
    doc_a = new_doc()
    msp = doc_a.modelspace()
    msp.add_text("图名：二层平面图", dxfattribs={"height": 300})
    msp.add_text("图号：JZ-002", dxfattribs={"height": 300})
    msp.add_text("比例：1:100", dxfattribs={"height": 300})
    doc_a.saveas(FIXTURES / "title_a.dxf")

    doc_b = new_doc()
    msp = doc_b.modelspace()
    msp.add_text("图名：二层平面图", dxfattribs={"height": 300})
    msp.add_text("图号：JZ-002", dxfattribs={"height": 300})
    msp.add_text("比例：1:50", dxfattribs={"height": 300})
    doc_b.saveas(FIXTURES / "title_b.dxf")


def make_doors():
    doc = new_doc()
    # 先创建图块定义（块内画一个简单矩形），再插入
    for name in ("M1021", "M0921", "C1515"):
        block = doc.blocks.new(name)
        block.add_lwpolyline(
            [(0, 0), (1000, 0), (1000, 2000), (0, 2000)], close=True
        )
    msp = doc.modelspace()
    for i in range(3):
        msp.add_blockref("M1021", (i * 3000, 0))
    for i in range(2):
        msp.add_blockref("M0921", (i * 3000, 5000))
    for i in range(4):
        msp.add_blockref("C1515", (i * 3000, 10000))
    doc.saveas(FIXTURES / "doors.dxf")

    with open(FIXTURES / "schedule_ok.csv", "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["编号", "数量"])
        writer.writerow(["M1021", 3])
        writer.writerow(["M0921", 2])
        writer.writerow(["C1515", 4])
    with open(FIXTURES / "schedule_bad.csv", "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["编号", "数量"])
        writer.writerow(["M1021", 3])
        writer.writerow(["M0921", 3])  # 故意写错：图纸只有 2 个
        writer.writerow(["C1515", 4])


def make_width():
    doc = new_doc()
    doc.layers.new("WALL")
    for name in ("M1021", "M0921"):
        block = doc.blocks.new(name)
        block.add_lwpolyline(
            [(0, 0), (1000, 0), (1000, 2000), (0, 2000)], close=True
        )
    msp = doc.modelspace()
    wall = {"layer": "WALL"}
    # 门洞 1：y=0 墙线，(0,0)-(5000,0) 与 (5900,0)-(10000,0)，缺口 900mm
    msp.add_line((0, 0), (5000, 0), dxfattribs=wall)
    msp.add_line((5900, 0), (10000, 0), dxfattribs=wall)
    # 门洞 2：y=5000 墙线，(0,5000)-(3000,5000) 与 (4000,5000)-(8000,5000)，缺口 1000mm
    msp.add_line((0, 5000), (3000, 5000), dxfattribs=wall)
    msp.add_line((4000, 5000), (8000, 5000), dxfattribs=wall)
    # 走道：y=10000 与 y=11500 两条平行墙线，各长 5000mm，间距 1500mm
    msp.add_line((0, 10000), (5000, 10000), dxfattribs=wall)
    msp.add_line((0, 11500), (5000, 11500), dxfattribs=wall)
    # 缺口旁的门图块：缺口 1 中点 (5450, 0) 旁放 M1021，缺口 2 中点 (3500, 5000) 旁放 M0921
    msp.add_blockref("M1021", (5450, 100))
    msp.add_blockref("M0921", (3500, 5100))
    doc.saveas(FIXTURES / "width.dxf")


def make_egress():
    doc = new_doc()
    doc.layers.new("ROOM")
    doc.layers.new("EXIT")
    msp = doc.modelspace()
    msp.add_lwpolyline(
        [(0, 0), (30000, 0), (30000, 20000), (0, 20000)],
        close=True,
        dxfattribs={"layer": "ROOM"},
    )
    msp.add_point((0, 0), dxfattribs={"layer": "EXIT"})
    doc.saveas(FIXTURES / "egress.dxf")


def make_layers():
    doc = new_doc()
    doc.layers.new("A-WALL")
    doc.layers.new("XYZ_RANDOM")
    doc.layers.new("A-EMPTY")
    msp = doc.modelspace()
    msp.add_line((0, 0), (1000, 0), dxfattribs={"layer": "A-WALL"})
    msp.add_line((0, 1000), (1000, 1000), dxfattribs={"layer": "XYZ_RANDOM"})
    msp.add_line((0, 2000), (1000, 2000), dxfattribs={"layer": "0"})
    doc.saveas(FIXTURES / "layers.dxf")


def main():
    import argparse
    global FIXTURES
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir",type=Path,required=True,
                        help="explicit directory for generated synthetic fixtures")
    FIXTURES = parser.parse_args().output_dir
    FIXTURES.mkdir(parents=True, exist_ok=True)
    make_title_ok()
    make_title_pair()
    make_doors()
    make_width()
    make_egress()
    make_layers()
    print(f"测试夹具已生成：{FIXTURES}")
    for path in sorted(FIXTURES.iterdir()):
        print(f"  {path.name}")


if __name__ == "__main__":
    main()
