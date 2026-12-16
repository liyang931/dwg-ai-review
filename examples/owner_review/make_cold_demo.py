"""Raw files for a fictitious small plant. No pre-registered project data."""
from pathlib import Path
import sys

import ezdxf
from openpyxl import Workbook


def build(root, book=True, book_issue="SYN-ISSUE-B2"):
    root.mkdir(parents=True, exist_ok=False)

    def make(source, code):
        doc = ezdxf.new("R2010")
        msp = doc.modelspace()
        for i, label in enumerate((f"图号：{code}", "楼层：2F", "轴线：B-D/4-6", "发行批次：SYN-ISSUE-B2")):
            msp.add_text(label, height=90, dxfattribs={"insert": (10, 3300-i*180)})
        return doc, msp

    a, plan = make("mechanical", "暖施-H12")
    plan.add_text("AHU-23 额定输入功率：11 kW", height=90, dxfattribs={"insert": (125, 1800)})
    plan.add_text("PUMP-7 额定输入功率：900 W", height=90, dxfattribs={"insert": (125, 1520)})
    a.saveas(root / "暖通平面.dxf")

    b, schedule = make("electrical", "电施-E09")
    rows = [("设备编号", "额定输入功率（kW）", "其他说明"),
            ("AHU-23", "12.5", "动力"),
            ("PUMP-7", "0.9", "动力")]
    for j, row in enumerate(rows):
        for i, cell in enumerate(row):
            schedule.add_text(cell, height=90, dxfattribs={
                "insert": (125+i*1250, 1900-j*260+(4 if i==1 else 0))})
    b.saveas(root / "电气设备表.dxf")

    if book:
        x = Workbook()
        sheet = x.active
        sheet.title = "设备安装清单"
        sheet.append(["安装清单（试验数据）"])
        if book_issue is not None:
            sheet.append(["发行批次", book_issue])
        sheet.append(["序号","项目编码","项目名称","项目特征描述","计量单位","工程量"])
        sheet.append([1,"09001","空调机组 AHU-23","设备本体","台",2])
        sheet.append([2,"09002","循环泵 PUMP-7","设计安装","台",1])
        sheet.append([3,"09003","空调机组 AHU-23","接口配套","项",1])
        x.save(root / "设备安装.xlsx")
        x.close()


if __name__ == "__main__":
    build(Path(sys.argv[1]))
