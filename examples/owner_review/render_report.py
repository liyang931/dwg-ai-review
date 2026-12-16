"""Render a synthetic read-only example from the actual audit JSON."""
import argparse
import hashlib
import json
from pathlib import Path

NAMES = {
    "CROSS_DRAWING_PARAMETER_DIFFERENCE": "同设备同字段参数不一致",
    "DRAWING_PARAMETER_EQUAL": "同字段单位换算一致",
    "PARAMETER_COMPARISON_PENDING": "同对象但只有单侧的同字段证据",
    "DUPLICATE_FULL_BOQ_LINE": "完整清单行重复，不累加",
    "REQUIRED_SEPARATE_BOQ_LINE_MISSING": "有独立列项依据、同版全范围未列",
    "BOQ_UNIT_DIMENSION_DIFFERENCE": "清单和图面计量单位维度不一致",
    "BOQ_QUANTITY_DIFFERENCE": "清单和图面标注量不同",
    "SUPPLY_INSTALL_SCOPE_DIFFERENCE": "清单供装范围与登记界面不一致",
    "BOQ_FEATURE_SPEC_DIFFERENCE": "清单规格字段与登记规格不一致",
    "DRAWING_QUANTITY_SOURCE_PENDING": "原生未知，数量不判",
    "MULTIPLE_ROWS_OR_INCLUDED_WORK": "多行拆分／含项不明",
    "BOQ_ROW_WITHOUT_DRAWING_MATCH": "清单行未找到独立图面匹配",
    "NO_DIRECT_BOQ_ROW_PENDING": "无直连项，可能已含",
    "BOQ_COMPARISON_PENDING": "对应图未核，数量不判",
    "BOQ_QUANTITY_EQUAL": "同口径量核对一致",
}
WORDS = {"CONFIRMED": "已证差异", "PENDING": "待核", "MATCHED": "已比对一致"}
FIELDS = {"input_power": "额定输入功率", "compressed_air_delivery": "排气量", "ventilation_flow": "排风量"}
SUPPLY = {"install_only": "甲供总包装", "supply_install": "总包供装"}


def safe(s):
    return str(s).replace("\\", "\\\\").replace("|", "\\|").replace("<", "&lt;").replace(">", "&gt;").replace("\n", " ")


def cite(e):
    if "sheet" in e:
        other = e.get("unmodeled_cells", [])
        return (f'{e["sheet"]}!第{e["row"]}行' +
                (f'（量{e["cells"]["quantity"]}）' if "cells" in e else "") +
                ("；未解释单元格 " + "、".join(other) if other else ""))
    if "search_scope" in e:
        return "Excel " + "/".join(e["sheets"]) + f'范围 {e["search_scope"]} 全部可读行'
    if "drawing" in e:
        return (f'{e["drawing"]}·{e["floor"]}·{e["axes"]}' +
                (f'·对象 {e["handle"]}' if "handle" in e else "（源文件待核）"))
    return e.get("file", "")


def why(f):
    k = f["kind"]
    if "canonical_values" in f:
        return (FIELDS.get(f.get("field"), "") + "：" +
                " / ".join(f["canonical_values"]) + " " + f["unit"])
    if "delta_drawing_minus_boq" in f:
        origin = "平面实例计数" if f["basis"] == "unique_plan_equipment" else "图面标注明示"
        return (f'{origin} {f["drawing_quantity"]} {f["canonical_unit"]}，'
                f'清单 {f["boq_quantity"]}，差 {f["delta_drawing_minus_boq"]}')
    if "boq_unit" in f:
        return f'图面 {f["drawing_unit"]}，清单 {f["boq_unit"]}；不计算两个单位的差值'
    if "approved_scope" in f:
        return f'已登记 {SUPPLY[f["approved_scope"]]}，清单 {SUPPLY[f["evidence"][-1]["supply"]]}'
    if "approved_spec" in f:
        return f'已登记 {f["approved_spec"]}，清单 {f["evidence"][-1]["feature"]}'
    if f.get("field"):
        return FIELDS.get(f["field"], f["field"]) + "与另一字段不能混比"
    if k == "REQUIRED_SEPARATE_BOQ_LINE_MISSING":
        return "发包界面规定应独立列项，已核该范围现有可读清单"
    if k == "DUPLICATE_FULL_BOQ_LINE":
        return "两行规格、单位、数量和供装全同，各自已记足整组"
    if k == "MULTIPLE_ROWS_OR_INCLUDED_WORK":
        return ("另有未解释的单元格，不能认定整行重复" if f.get("reason") ==
                "additional_unreviewed_row_fields" else "有多行，未证明全量重复或各自独立")
    if k == "NO_DIRECT_BOQ_ROW_PENDING":
        return "另一行可能已含该设备，不能判漏"
    if k == "BOQ_ROW_WITHOUT_DRAWING_MATCH":
        return "含项或未覆盖，不认定多列"
    if k in {"DRAWING_QUANTITY_SOURCE_PENDING", "BOQ_COMPARISON_PENDING"}:
        return "相应源文件或范围未核实，不能报缺项或给数量"
    return f.get("reason", "")


def render(report):
    lines = [f'# DWG-AI Review {report["version"]}｜两条主线实跑示例', "",
             "直接阅读即可，不用安装。结果由下列全合成 DXF 与已有 XLSX 实际跑出，不是实盘工程意见。", "",
             "**边界：**独立审图；有同版既有清单再对图。不编清单、不套定额、不取费、不出控制价、结算量或法定合规结论。", "",
             f'共同发行批次：{report["issued_snapshot"]}；case SHA-256：{report["case_sha256"]}。', ""]
    for track, title in (("drawing", "① 图纸错误"), ("boq", "② 清单错误")):
        part = report[track]
        n = part["counts"]
        lines += [f'## {title}：{n["CONFIRMED"]} 条已证差异，{n["PENDING"]} 条待核，{n["MATCHED"]} 条已比对一致', "",
                  "| 状态 | 对象 | 本次结论 | 回到原图／清单 |",
                  "|---|---|---|---|"]
        for item in part["findings"]:
            vals = [WORDS[item["status"]], item["object"] or item["scope"] or "—",
                    NAMES.get(item["kind"], item["kind"]) + "：" + why(item),
                    "；".join(cite(e) for e in item["evidence"])]
            lines.append("| " + " | ".join(safe(s) for s in vals) + " |")
        lines.append("")
    lines += ["## 可复验与未覆盖", "",
              "- ZIP 的 demo/data/ 包含图、已有清单、范围索引和固定演示摘要。demo/result.json 保留图纸SHA、CAD句柄、楼层轴线、Excel源行及单元格；表格短定位不能脱离其源文件使用。",
              "- **程序自动做的**：回读文件字节，从普通DXF抽明确参数、标注数量或唯一实例，从已有Excel读取源行，区分同单位、差值、疑似包含和不可核。**提前登记的**：共同发行批次、审查范围、支持图层及模拟供装界面；不是程序自行推定的。",
              "- 本次未使用生产图。原生不可读例是故意不合法的虚构头样本；原生天正语义、复杂管网连通与必要节点、自由文本清单特征、现场和造价真实性没有通过本轮验收。",
              "- 未改用户已安装技能或设置。CLI 与真实 stdio 的接口校验见装包验收记录；实际用户客户端从自然语句自动选用 Skill 另验。", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path)
    p.add_argument("output", type=Path)
    a = p.parse_args()
    raw = a.input.read_bytes()
    report = json.loads(raw)
    assert report["version"] == "v0.4.7-lab" and report["independently_pinned"]
    text = render(report) + f'\n示例 JSON SHA-256：{hashlib.sha256(raw).hexdigest()}。\n'
    with a.output.open("x", encoding="utf-8", newline="\n") as fp:
        fp.write(text)
