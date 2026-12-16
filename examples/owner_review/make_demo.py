"""Create entirely fictitious, byte-pinned fixtures. Never run on project files."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

import ezdxf
from openpyxl import Workbook
import json
import hashlib

ISSUE = "DEMO-2026-R3"
S1 = "L1-GRID-A"
S2 = "L2-GRID-A"
HEADER = ("对象编号", "部位编号", "单位", "工程量", "计量口径", "供装范围", "项目特征")


def file_sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _dxf(path, labels, instances=()):
    d = ezdxf.new("R2010")
    d.header["$INSUNITS"] = 4
    d.layers.new("OWNER-AUDIT")
    model = d.modelspace()
    for i, label in enumerate(labels):
        model.add_text(label, dxfattribs={"layer": "OWNER-AUDIT", "height": 180,
                                           "insert": (0, 1000 + i * 500)})
    if instances:
        b = d.blocks.new("DEMO-EQUIPMENT")
        b.add_circle((0, 0), 250)
        for i, (group, instance) in enumerate(instances):
            ins = model.add_blockref("DEMO-EQUIPMENT", (3000 + 750 * i, 800),
                                     dxfattribs={"layer": "OWNER-AUDIT"})
            ins.add_attrib("AUDIT_ITEM", group, insert=(3000 + 750 * i, 800))
            ins.add_attrib("AUDIT_INSTANCE", instance, insert=(3000 + 750 * i, 800))
    d.saveas(path)


def save_case(root, case):
    p = root / "case.json"
    p.write_text(json.dumps(case, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    result = file_sha(p)
    (root / "DEMO_CASE_SHA256.txt").write_text(result + "\n", encoding="ascii")
    return result


def build(root):
    root.mkdir(parents=True, exist_ok=False)
    _dxf(root / "A-ELECTRICAL.dxf", (
        "AC-01 | 额定输入功率=37 kW",
        "AC-02 | 额定输入功率=37 kW",
        "AC-03 | 排风量=150 m³/min",
    ))
    _dxf(root / "B-PROCESS.dxf", (
        "AC-01 | 额定输入功率=37000 W",
        "AC-02 | 额定输入功率=45 kW",
        "AC-03 | 排气量=6 m³/min",
    ))
    _dxf(root / "C-PACKAGE-PLAN.dxf", (
        "FFU-01 | 设计数量=12 台",
        "CLEAN-LIFT | 设计数量=1 台",
        "FAN-CAB | 设计数量=1 台",
        "AIRLOCK | 设计数量=2 台",
        "AIR-COVER | 设计数量=2 台",
        "DUCT-01 | 设计数量=20 m",
        "FLOOR-EDGE | 设计数量=3 m",
        "SPEC-01 | 设计数量=1 台",
        "OWNER-SUPPLIED | 设计数量=1 台",
    ), (("FAN-PHYSICAL", "SF-101"), ("FAN-PHYSICAL", "SF-102")))
    (root / "D-NATIVE-UNREADABLE.dwg").write_bytes(
        b"AC1018|SYNTHETIC HEADER SAMPLE ONLY|NOT A VALID DWG\n")
    book = Workbook()
    ws = book.active
    ws.title = "装修安装清单"
    ws.append(HEADER)
    ws.append(("FFU-01", S1, "台", 10, "设计标注", "总包供装", "规格=FFU-A"))
    ws.append(("DUCT-01", S1, "㎡", 20, "设计标注", "总包供装", "规格=DUCT-A"))
    ws.append(("AIRLOCK", S1, "台", 2, "设计标注", "总包供装", "规格=AL-2"))
    ws.append(("AIRLOCK", S1, "台", 2, "设计标注", "总包供装", "规格=AL-2"))
    ws.append(("AIR-COVER", S1, "台", 1, "设计标注", "总包供装", "规格=ACV-1"))
    ws.append(("AIR-COVER", S1, "台", 1, "设计标注", "已含其他项", "规格=ACV-1"))
    ws.append(("ELECTRICAL-BUNDLE", S1, "项", 1, "设计标注", "总包供装", "含 FAN-CAB 控制柜"))
    ws.append(("FLOOR-EDGE", S1, "mm", 3000, "设计标注", "总包供装", "规格=FE-01"))
    ws.append(("FFU-02", S2, "台", 1, "设计标注", "总包供装", "规格=FFU-A"))
    ws.append(("FAN-PHYSICAL", S1, "台", 2, "独立设备计数", "总包供装", "规格=FP-01"))
    ws.append(("SPEC-01", S1, "台", 1, "设计标注", "总包供装", "规格=SIDE-75"))
    ws.append(("OWNER-SUPPLIED", S1, "台", 1, "设计标注", "总包供装", "规格=OS-01"))
    book.save(root / "existing-boq.xlsx")
    book.close()

    def source(name, code, revision, scope, role, floor):
        p = root / name
        return {"file": name, "sha256": file_sha(p), "drawing": code, "revision": revision,
                "issue": ISSUE, "scope": scope, "floor": floor, "axes": "A–B/1–3",
                "layout": "Model", "layer": "OWNER-AUDIT", "role": role}

    def scope_rule(obj, line, supply="总包供装", feature=None):
        data = {"scope": S1, "object": obj, "supply": supply, "basis": "设计标注",
                "separate_line": True, "locator": "合成发包界面签认样例 QS-SYN-01／第" + str(line) + "条"}
        if feature:
            data["feature"] = feature
        return data

    quantities = source("C-PACKAGE-PLAN.dxf", "建施-06", "A3", S1, "quantity", "1F")
    quantities["equipment_block"] = "DEMO-EQUIPMENT"
    case = {"schema": "owner-review-case/1", "issue": ISSUE, "drawings": [
        source("A-ELECTRICAL.dxf", "电施-05", "E3", S1, "parameters", "1F"),
        source("B-PROCESS.dxf", "气施-02", "P3", S1, "parameters", "1F"),
        quantities,
        source("D-NATIVE-UNREADABLE.dwg", "建施-07", "A3", S2, "quantity", "2F"),
    ], "boq": {"file": "existing-boq.xlsx", "sha256": file_sha(root / "existing-boq.xlsx"),
               "issue": ISSUE, "header_row": 1, "sheets": ["装修安装清单"], "complete_scopes": [S1, S2]},
        "scope_rules": [
            scope_rule("CLEAN-LIFT", 1), scope_rule("AIRLOCK", 2), scope_rule("FAN-CAB", 3),
            scope_rule("SPEC-01", 4, feature="规格=SIDE-50"), scope_rule("OWNER-SUPPLIED", 5, supply="甲供总包装"),
        ]}
    return case, save_case(root, case)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("destination", type=Path)
    args = p.parse_args()
    print(build(args.destination)[1])
