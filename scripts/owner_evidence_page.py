"""Offline locator-only evidence page from this run's owner_review result.

Do not pass JSON received as an attachment as a trusted run. This renderer does
not establish issuance or re-check a CAD file. The caller passes the in-memory
MCP structured result (or the locally captured result from its own run).
"""
from __future__ import annotations

import argparse
from collections import Counter
from decimal import Decimal, InvalidOperation
from html import escape
import math
from pathlib import Path
import re
import sys
import unicodedata

from owner_sources import InputError, json_exact

SCHEMA = "owner-review-result/1"
MAX_JSON = 1024 * 1024
MAX_HTML = 1024 * 1024
DIGEST = re.compile(r"[a-f0-9]{64}\Z")
HANDLE = re.compile(r"[0-9A-Fa-f]{1,16}\Z")
CELL = re.compile(r"[A-Z]{1,3}[1-9][0-9]{0,6}\Z")
NUMBER = re.compile(r"[+-]?(?:[0-9]{1,24}(?:\.[0-9]{0,20})?|\.[0-9]{1,20})\Z")
FLAGS = {
    "CONFIRMED": ("已证差异", "confirmed"),
    "PENDING": ("待核", "pending"),
    "MATCHED": ("已比对一致", "matched"),
}
TITLES = {
    "drawing": "图纸审查",
    "boq": "已有清单对图",
}
KINDS = {
    "CROSS_DRAWING_PARAMETER_DIFFERENCE": "同对象、同字段的图间参数冲突",
    "DRAWING_PARAMETER_EQUAL": "单位换算后参数一致",
    "PARAMETER_COMPARISON_PENDING": "图间参数证据不足",
    "DRAWING_PARAMETER_SOURCE_PENDING": "图纸参数来源未核实",
    "NO_REGISTERED_PARAMETER_DRAWINGS": "没有登记可对照的参数图",
    "NO_SUPPORTED_PARAMETER_LABELS": "未读到受支持的参数标签",
    "DRAWING_QUANTITY_SOURCE_PENDING": "图面数量来源未核实",
    "NO_SUPPORTED_DRAWING_QUANTITY": "未读到受支持的图面数量",
    "BOQ_QUANTITY_DIFFERENCE": "同口径图面量与清单量不同",
    "BOQ_QUANTITY_EQUAL": "同口径数量一致",
    "BOQ_UNIT_DIMENSION_DIFFERENCE": "图面与清单单位维度不同",
    "BOQ_ISSUE_NOT_SAME": "清单版次与图纸发行批次不一致",
    "BOQ_INTAKE_PENDING": "清单登记或取件未完成",
    "BOQ_SOURCE_COVERAGE_PENDING": "未证明清单已完整覆盖",
    "BOQ_COMPARISON_PENDING": "图与表尚不能确定比较",
    "BOQ_ROW_WITHOUT_DRAWING_MATCH": "此清单行没有已证的图面匹配",
    "MULTIPLE_ROWS_OR_INCLUDED_WORK": "多行拆分、含项或其他字段需核",
    "DUPLICATE_FULL_BOQ_LINE": "有证据的整行重复",
    "REQUIRED_SEPARATE_BOQ_LINE_MISSING": "有证据的应单列项目未列",
    "NO_DIRECT_BOQ_ROW_PENDING": "未找到直接行，仍不能判定漏项",
    "MEASUREMENT_BASIS_NOT_SAME": "图面和表中计量口径不一致",
    "BOQ_FEATURE_SPEC_DIFFERENCE": "规格与已登记要求冲突",
    "BOQ_FEATURE_NOT_COMPARABLE": "规格写法无法同口径对照",
    "SUPPLY_INSTALL_SCOPE_DIFFERENCE": "供装界面与已登记要求冲突",
    "INCLUDED_OR_PARTIAL_SCOPE_PENDING": "该行已含或只覆盖部分范围",
    "LUMP_SUM_NOT_DIRECTLY_COMPARABLE": "整项包干与图面量不能直接比较",
    "NO_COMPARABLE_BOQ_SCOPE": "没有可对图的清单范围",
    "INTAKE_PENDING": "输入证据未通过检查",
    "COLD_DRAWING_SOURCE_PENDING": "部分图源或空间暂不可核",
    "COLD_NO_SUPPORTED_PARAMETER_READING": "没有读到支持范围内的标注",
    "COLD_PARAMETER_READINGS_PENDING": "已定位标注，尚不能跨图对照",
    "COLD_PARAMETER_HINT_DIFFERENT": "两侧读数不同，是否为同一发行待核",
    "COLD_PARAMETER_HINT_EQUIVALENT": "读数换算相同，来源一致性待核",
    "COLD_BOQ_ISSUE_UNPROVEN": "清单和图纸没有独立的同版证据",
    "COLD_BOQ_ISSUE_HINT_MISMATCH": "清单与图纸的发行提示不一致（未对图）",
    "COLD_BOQ_POSSIBLE_ROW": "对应设备编号的候选清单行（尚未核量）",
    "COLD_BOQ_DRAWING_REQUIRED": "只有清单，没有可对图的图源",
    "COLD_BOQ_ROW_AMBIGUOUS": "同一清单行可能对应多个设备",
    "COLD_TABLE_AMBIGUOUS": "设备表这一格有多种读法",
    "COLD_WORKBOOK_COVERAGE_PENDING": "清单结构或范围未核实",
}
REASONS = {
    "issuance_pin_not_independently_bound": "发行和覆盖证据未独立绑定",
    "case_pin_mismatch": "当前案例与独立保留的摘要不符",
    "project_root_not_configured": "没有已授权的本地资料根",
    "native_dwg_semantics_pending": "原生对象未读懂，不能作为量或缺项的依据",
    "opaque_entities_not_resolved": "代理或自定义对象没有得到验证",
    "custom_class_semantics_not_resolved": "自定义类未验证",
    "drawing_has_xref_dependency": "本空间引用了外部图，覆盖未证",
    "drawing_issue_not_same": "图纸不属于同次发行",
    "drawing_hash_mismatch": "恢复的图纸字节和独立登记摘要不符",
    "boq_hash_mismatch": "恢复的清单字节和独立登记摘要不符",
    "do_not_compare_different_issuances": "未读错版工作簿的行，也未计算差量",
    "boq_not_supplied": "没有清单登记",
    "scope_floor_axes_inconsistent": "同一范围的楼层或轴线不一致",
    "boq_required_columns_pending": "清单表头缺少可定位的必要字段",
    "parameter_multiple_values_in_one_drawing": "一张图里同对象同字段出现不止一个读数",
    "one_matching_field_source_only": "另一侧没有同字段的可比证据",
    "parameter_unit_or_value_unresolved": "字段单位或读数未验证",
    "registered_scope_has_unresolved_source": "相关范围还有未确认的来源",
    "workbook_coverage_not_proven": "清单范围未证明完整",
    "unmapped_boq_row_fields_pending": "有未能映射到清单字段的行",
    "scope_multiple_unregistered_or_unreadable_drawings": "对应图源不唯一或不可读",
    "drawing_quantity_ambiguous": "图面数量或口径不唯一",
    "scope_inclusion_or_coverage_unproven": "是否已含、范围是否完整或是否应单列，尚未证明",
    "additional_unreviewed_row_fields": "存在未解释的其他单元格，不能认定整行重复",
    "not_verified_extra": "没有证据认定这行是多列",
    "cold_scope_not_bound": "未读到唯一楼层及轴线，不跨图比较",
    "cold_drawing_identity_not_distinct": "没有两张图的独立图号或源身份",
    "cold_drawing_issue_hints_differ": "图面发行提示互相冲突，读数不对比",
    "cold_need_second_distinct_source": "没有第二个独立来源",
    "cold_same_file_multiple_values": "同一源内的读数不能当成多专业证据",
    "cold_no_independent_issuance": "尚未证明同一发行；不确认设计错误、清单差量、漏项或通过",
    "cold_unrecognized_not_absent": "当前只读支持的明文字段；读不到不等于不存在",
    "cold_opaque_or_xref_source": "代理或引用影响对应图源，当前只回查已读标注",
    "cold_boq_header_not_unique": "无法唯一确定普通表头和应查列",
    "cold_no_drawing_no_comparison": "没有图，不运行清单对图",
    "cold_multiple_workbooks": "当前不能确定哪份表与这批图对应",
    "cold_multiple_object_tokens": "同比对行存在多个设备编号，不能唯一匹配",
    "cold_table_cell_ambiguous": "同一行同字段附近出现多个数值，未任选其一",
    "cold_table_unit_not_proven": "表头和数值没有一致可证的单位",
    "cold_table_spacing_unproved": "设备表的列或连续行距证据不足，未跨空隙认读数字",
    "cold_selected_file_too_large": "文件超过本次初审读取上限，其他已入范围的文件照审；不能据此判缺",
    "cold_multiple_boq_rows": "多行可能分别覆盖不同工作内容；不能算重复或差量",
    "formula_or_hidden_row_pending": "公式、错误单元格或隐藏行未核",
}
FIELD = {"input_power": "额定输入功率", "cooling_capacity": "制冷量",
         "compressed_air_delivery": "排气量", "ventilation_flow": "排风量"}
BASIS = {"stated_design_quantity": "设计标注，不是现场实测",
         "unique_plan_equipment": "平面独立设备实例计数"}
CELLS = {"object": "对象", "scope": "部位", "unit": "单位", "quantity": "数量",
         "basis": "计量口径", "supply": "供装", "feature": "项目特征"}
CSS = """*{box-sizing:border-box}html{color-scheme:light;scroll-behavior:auto}
body{margin:0;background:#edf2f2;color:#132724;font:16px/1.55 system-ui,sans-serif}
main{max-width:1120px;margin:auto;padding:2rem 1.4rem}h1,h2,h3,p{margin:.2rem 0 .68rem}
h1{font-size:clamp(2rem,4vw,3.2rem);line-height:1.13;letter-spacing:-.045em}
h2{font-size:1.65rem}h3{font-size:1.15rem}p{overflow-wrap:anywhere}
.hero,.track{background:#fff;border:1px solid #c3d3d1;border-radius:1.1rem;padding:1.25rem;margin:0 0 1.1rem}
.hero{border-top:6px solid #146b5a}.lead{max-width:74ch}.micro{color:#354e4a;font-size:.9rem}
.chips,.nav,.loclinks,.metrics{display:flex;flex-wrap:wrap;gap:.55rem}
.nav{margin-top:.9rem}.metrics{margin:.5rem 0}
a{color:#075844;text-underline-offset:.18rem}a:hover{color:#003529}a:focus-visible{outline:2px solid #075844;outline-offset:.18rem}
.pill,.nav a,.loclinks a{display:inline-block;border-radius:.45rem;padding:.22rem .52rem;background:#edf4f1}
.confirmed{color:#77251c;background:#ffe9e4}.pending{color:#5c3905;background:#fff0d3}
.matched{color:#17513b;background:#e3f3e8}.index{border-top:1px solid #d5e0df;border-bottom:1px solid #d5e0df;padding:.5rem .2rem;margin:.8rem 0}
.index li{margin-bottom:.2rem}.item{margin:1rem 0;padding:.9rem .82rem .9rem 1rem;border:1px solid #d1dedc;border-left:4px solid #799e96;border-radius:.72rem}
.item-head{display:flex;flex-wrap:wrap;align-items:baseline;gap:.5rem}
.facts{box-shadow:inset 0 0 0 1px #d5e2df;border-radius:.5rem;background:#f2f7f6;padding:.35rem .65rem;font-weight:650}
.locators{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,250px),1fr));gap:.55rem;margin-top:.55rem}
.locator{border:1px solid #d5e0df;background:#fff;border-radius:.55rem;padding:.6rem;min-width:0}
dl{display:grid;grid-template-columns:minmax(5.5rem,auto) 1fr;gap:.12rem .5rem;font-size:.9rem;margin:.3rem 0 .45rem}
dt{color:#405653}dd{margin:0;overflow-wrap:anywhere}code{overflow-wrap:anywhere;font-size:.88em}
:target{outline:3px solid #408174;outline-offset:.14rem}footer{color:#495d57;font-size:.86rem}
@media(max-width:520px){main{padding:.8rem}.hero,.track{padding:.8rem}.item{padding:.65rem}}
@media print{body{background:#fff}.item,.locator{break-inside:avoid}a{color:#132724}}
"""
CSP = ("default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
       "form-action 'none'; connect-src 'none'; object-src 'none'")


class EvidencePageError(ValueError):
    pass


def _require(condition, code):
    if not condition:
        raise EvidencePageError(code)


def _text(value, limit=280):
    if not isinstance(value, str):
        return ""
    # Do not let content change the apparent direction or line breaks of a locator.
    return "".join(c for c in value[:limit] if unicodedata.category(c) not in {"Cc", "Cf", "Cs"}).strip()


def _txt(value, limit=280):
    return escape(_text(value, limit), quote=True)


def _file(value):
    return _text(value).replace("\\", "/").rsplit("/", 1)[-1]


def _is_sha(value):
    return isinstance(value, str) and DIGEST.fullmatch(value) is not None


def _has_dwg_locator(e):
    return bool(_text(e.get("layout")) and _file(e.get("file")) and _is_sha(e.get("sha256"))
                and HANDLE.fullmatch(_text(e.get("handle"))))


def _is_dwg_position(e):
    return bool(_has_dwg_locator(e) and _text(e.get("drawing")) and
                _text(e.get("floor")) and _text(e.get("axes")))


def _has_sheet_locator(e):
    row=e.get("row")
    return bool(_file(e.get("file")) and _is_sha(e.get("sha256")) and _text(e.get("sheet"))
                and type(row) is int and 0 < row <= 1048576 and isinstance(e.get("cells"),dict)
                and any(CELL.fullmatch(_text(c)) and
                        _text(c).lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ")==str(row)
                        for c in e["cells"].values()))


def _is_sheet_position(e):
    cells = e.get("cells")
    row = e.get("row")
    return bool(_file(e.get("file")) and _is_sha(e.get("sha256")) and _text(e.get("sheet"))
                and type(row) is int and 0 < row <= 1048576 and isinstance(cells, dict)
                and CELL.fullmatch(_text(cells.get("object"))) and CELL.fullmatch(_text(cells.get("quantity")))
                and _text(cells["object"]).lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ") == str(row)
                and _text(cells["quantity"]).lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ") == str(row))


def _closed_scope(e):
    return bool(_file(e.get("file")) and _is_sha(e.get("sha256")) and _text(e.get("search_scope"))
                and _text(e.get("searched_object")) and isinstance(e.get("sheets"), list)
                and e["sheets"] and all(_text(s) for s in e["sheets"]))


def _badge(status):
    label, cls = FLAGS[status]
    return f'<span class="pill {cls}">{label}</span>'


def _value(value):
    s = _text(value, 48)
    if not NUMBER.fullmatch(s):
        return ""
    try:
        n = Decimal(s)
    except InvalidOperation:
        return ""
    return format(n.normalize(), "f") if n else "0"


def _line(label, value, monospace=False):
    s = _txt(value)
    if not s:
        return ""
    return f'<dt>{label}</dt><dd>{("<code>" + s + "</code>") if monospace else s}</dd>'


def _xy(value):
    if isinstance(value, list) and len(value) == 2 and all(
            type(n) in (int, float) and abs(n) < 1e12 and math.isfinite(n) for n in value):
        return "，".join(str(n) for n in value)
    return ""


def _position(e):
    lines = _line("文件", _file(e.get("file")))
    if _has_dwg_locator(e):
        title = "图纸对象定位" if _is_dwg_position(e) else "读到图面对象，图号或范围未核"
        for label, k in (("图号", "drawing"), ("修订", "revision"), ("楼层 / 轴线", None),
                         ("布局", "layout"), ("图层", "layer"), ("句柄", "handle")):
            value = e.get(k) if k else " / ".join((_text(e.get("floor")), _text(e.get("axes"))))
            lines += _line(label, value, k == "handle")
        path = e.get("insert_path")
        if isinstance(path, list) and path and len(path) <= 16 and all(HANDLE.fullmatch(_text(p)) for p in path):
            lines += _line("块参照路径", " / ".join(path), True)
        lines += _line("图面坐标 X, Y", _xy(e.get("xy")), True)
        if e.get("method") in ("ordinary_parameter_note","horizontal_equipment_table"):
            lines += _line("读到的原标注", _text(e.get("observed_text"),180))
            for k,label in (("object_cell_handle","设备编号单元句柄"),
                            ("unit_header_handle","字段表头句柄")):
                handle = _text(e.get(k))
                if HANDLE.fullmatch(handle):
                    lines += _line(label, handle,True)
            lines += _line("设备编号原标注", _text(e.get("observed_object_text"),180))
            lines += _line("字段表头原标注", _text(e.get("observed_header_text"),180))
    elif _has_sheet_locator(e):
        title = "清单行定位" if _is_sheet_position(e) else "清单候选行定位"
        lines += _line("工作表", e.get("sheet")) + _line("所在行", f"第 {e['row']} 行")
        for k, label in CELLS.items():
            cell = _text(e["cells"].get(k))
            if CELL.fullmatch(cell) and cell.lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ") == str(e["row"]):
                lines += _line(label + "单元格", cell, True)
        extras = e.get("unmodeled_cells")
        if isinstance(extras, list):
            valid = [c for c in extras[:40] if isinstance(c, str) and CELL.fullmatch(c)]
            lines += _line("未解释单元格", "、".join(valid), True)
        token = _text(e.get("object_token_cell"))
        if CELL.fullmatch(token) and token.lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ")==str(e["row"]):
            lines += _line("读取设备编号的位置",token,True)
    elif _closed_scope(e):
        title = "清单搜索范围，不是虚构的清单行"
        lines += _line("工作表", " / ".join(_text(s) for s in e["sheets"][:8]))
        lines += _line("搜索范围", e.get("search_scope")) + _line("搜索对象", e.get("searched_object"))
    elif e.get("declared_issue") is not None and e.get("expected_issue") is not None:
        title = "清单版次证据（未对图）"
        lines += _line("清单声明批次", e["declared_issue"]) + _line("图纸发行批次", e["expected_issue"])
        lines += _line("清单批次提示位置",
                       ("!".join((_text(e["issue_hint_sheet"]),_text(e["issue_hint_cell"])))
                        if "issue_hint_sheet" in e and "issue_hint_cell" in e else ""))
    else:
        title = "登记来源（对象或行未定位）"
        lines += _line("登记图号", e.get("drawing")) + _line("登记楼层", e.get("floor"))
        lines += _line("登记轴线", e.get("axes"))
        if isinstance(e.get("sheets"), list):
            lines += _line("登记工作表", " / ".join(_text(s) for s in e["sheets"][:8]))
        if isinstance(e.get("issue_hints"),list):
            lines += _line("工作簿版次提示"," / ".join(_text(x) for x in e["issue_hints"][:8]) or "文件中未识别到")
        n=e.get("reading_limit_bytes")
        if type(n) is int and 0 < n <= 1024*1024*1024:
            lines += _line("本次读取上限",f"{n//(1024*1024)} MiB")
    if _is_sha(e.get("sha256")):
        label = "登记文件 SHA-256" if title.startswith("登记") or e.get("declared_issue") else "定位源 SHA-256"
        lines += _line(label, e["sha256"], True)
    return title, lines


def _reason(f):
    names = []
    codes = f.get("reasons", [])
    codes = codes[:10] if isinstance(codes, list) else []
    for c in [f.get("reason"), *codes]:
        if isinstance(c, str) and c in REASONS and REASONS[c] not in names:
            names.append(REASONS[c])
    if not names:
        names = ["现有证据不足，不能据此判定通过、漏项或差量。"]
    return "；".join(names)


def _fact(f):
    if f["status"] == "PENDING":
        if f["kind"] in ("COLD_PARAMETER_HINT_DIFFERENT","COLD_PARAMETER_HINT_EQUIVALENT"):
            vals=f.get("provisional_values")
            if isinstance(vals,list) and 1 < len(vals) <= 8 and all(_value(v) for v in vals):
                return ("候选读数："+" / ".join(_value(v) for v in vals)+" "+_text(f.get("unit"),28)+
                        "；"+_reason(f))
        return _reason(f)
    unit = _text(f.get("unit"), 28)
    if isinstance(f.get("canonical_values"), list):
        values = [_value(x) for x in f["canonical_values"][:12]]
        if values and all(values):
            return f"{FIELD.get(f.get('field'), '同一字段')}：{' / '.join(values)} {unit}"
    if isinstance(f.get("drawing_quantity"), str):
        d, b, delta = [_value(f.get(k)) for k in ("drawing_quantity", "boq_quantity",
                                                 "delta_drawing_minus_boq")]
        if d and b and delta:
            basis = BASIS.get(f.get("basis"), "已登记计量口径")
            return f"图示 {d} · 清单 {b} · 图减清单 {delta} {_text(f.get('canonical_unit'),28)}（{basis}）"
    if f["kind"] == "BOQ_UNIT_DIMENSION_DIFFERENCE":
        return "图面 " + _text(f.get("drawing_unit")) + " · 清单 " + _text(f.get("boq_unit")) + "；未计算差量"
    if f["kind"] == "REQUIRED_SEPARATE_BOQ_LINE_MISSING":
        return "只针对独立证据已确认应分列的范围。定位卡显示图面与所搜清单范围，不虚构清单行。"
    if f["kind"] == "DUPLICATE_FULL_BOQ_LINE":
        return "两个清单行各自覆盖同一整组图面量；不累加。"
    return "请对照以下位置和相同版次的原文件。"


def _check_findings(part, track, trusted):
    _require(isinstance(part, dict), "missing_track_result")
    rows, counts, skipped = part.get("findings"), part.get("counts"), part.get("truncated")
    _require(isinstance(rows, list) and len(rows) <= 160, "findings_budget_or_type")
    _require(isinstance(counts, dict) and set(counts) == set(FLAGS) and
             all(type(n) is int and 0 <= n <= 10000 for n in counts.values()), "invalid_counts")
    _require(trusted or not (counts["CONFIRMED"] or counts["MATCHED"]),
             "independent_pin_required_for_decisions")
    _require(type(skipped) is int and 0 <= skipped <= 10000, "invalid_truncation_count")
    calculated = Counter()
    for f in rows:
        _require(isinstance(f, dict) and _text(f.get("status")) in FLAGS and
                 _text(f.get("status")) == f.get("status") and _text(f.get("kind")),
                 "invalid_finding")
        e = f.get("evidence")
        _require(isinstance(e, list) and len(e) <= 300 and all(isinstance(x, dict) for x in e), "invalid_evidence")
        calculated[f["status"]] += 1
        if f["status"] != "PENDING":
            _require(trusted, "independent_pin_required_for_decisions")
            d = [p for p in e if _is_dwg_position(p)]
            b = [p for p in e if _is_sheet_position(p)]
            if track == "drawing":
                _require(len({p["sha256"] for p in d}) >= 2, "drawing_comparison_lacks_two_source_positions")
            elif f["kind"] == "REQUIRED_SEPARATE_BOQ_LINE_MISSING":
                _require(d and any(_closed_scope(p) for p in e) and _text(f.get("scope_decision_locator")),
                         "missing_item_lacks_independent_scope_and_positions")
            else:
                _require(d and b, "boq_comparison_lacks_two_source_positions")
                if f["kind"] == "DUPLICATE_FULL_BOQ_LINE":
                    _require(len({(p["sha256"], p["sheet"], p["row"]) for p in b}) >= 2,
                             "duplicate_lacks_two_sheet_rows")
    _require(sum(counts.values()) == len(rows) + skipped and
             all(calculated[x] <= n for x, n in counts.items()), "inconsistent_result_counts")
    state = ("HAS_CONFIRMED_DIFFERENCE" if counts["CONFIRMED"] else "HAS_PENDING" if counts["PENDING"]
             else "NO_DIFFERENCE_IN_CHECKED_SCOPE" if counts["MATCHED"] else "NOT_RUN")
    _require(part.get("status") == state, "inconsistent_track_state")
    return rows, counts, skipped


def _item(f, anchor, top):
    title = KINDS.get(_text(f.get("kind")), "需要核对的记录")
    obj = _text(f.get("object")) or _text(f.get("scope"))
    prefix = '<span>' + _txt(obj) + '</span> · ' if obj else ""
    title_markup = prefix + title
    parts = [f'<article class="item" id="{anchor}">',
             f'<div class="item-head">{_badge(f["status"])}<h3>{title_markup}</h3></div>',
             f'<p class="facts">{_txt(_fact(f),470)}</p>']
    local = [_position(e) for e in f["evidence"]]
    values = f.get("canonical_values")
    informative = f["status"] in {"CONFIRMED", "MATCHED"}
    if informative and isinstance(values, list) and len(values) == len(local) and all(
            _is_dwg_position(e) for e in f["evidence"]):
        unit = _text(f.get("unit"), 28)
        if all(_value(v) for v in values):
            local = [(title, _line("这一侧读数", _value(v) + " " + unit) + lines)
                     for (title, lines), v in zip(local, values)]
    if local:
        parts.append('<div class="loclinks">' + "".join(
            f'<a href="#{anchor}-e{i}">{i} · {title}</a>' for i, (title, _) in enumerate(local, 1)) + '</div>')
        parts.append('<div class="locators">')
        for i, (caption, lines) in enumerate(local, 1):
            parts.append(f'<section class="locator" id="{anchor}-e{i}"><strong>{i} · {caption}</strong>'
                         f'<dl>{lines}</dl><a href="#{anchor}">回到这条问题</a></section>')
        parts.append('</div>')
    if f["status"] != "PENDING" and f["kind"] in {
            "REQUIRED_SEPARATE_BOQ_LINE_MISSING", "DUPLICATE_FULL_BOQ_LINE"}:
        if _text(f.get("scope_decision_locator")):
            parts.append('<p class="micro">独立范围证据定位：' + _txt(f["scope_decision_locator"]) + '</p>')
    for flag,label in (("more_rows","候选清单行"),("more_evidence","候选读数位置")):
        omitted=f.get(flag)
        if type(omitted) is int and 0 < omitted <= 10000:
            parts.append(f'<p class="micro">另有 {omitted} 个{label}未展示，不代表已核完整。</p>')
    parts.append(f'<p class="micro"><a href="#{top}">回到此项列表</a></p></article>')
    return title_markup, "\n".join(parts)


def render_evidence_page(report):
    """Render exactly the result of a local authorized run, never read sources or write files."""
    _require(isinstance(report, dict) and report.get("schema") == SCHEMA, "unsupported_owner_result_schema")
    _require(report.get("compliance_status") == "UNKNOWN" and report.get("may_decide_compliance") is False and
             report.get("may_certify_quantity") is False, "unexpected_owner_result_authority")
    side = report.get("track")
    _require(side in ("drawing", "boq", "both"), "unsupported_selected_track")
    sha = report.get("case_sha256")
    trusted = (report.get("independently_pinned") is True and _is_sha(sha) and
               not report.get("intake_error"))
    body = ['<!doctype html>', '<html lang="zh-Hans"><head><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width,initial-scale=1">',
            f'<meta http-equiv="Content-Security-Policy" content="{escape(CSP,quote=True)}">',
            '<title>图纸与已有清单 · 审查证据</title>', '<style>' + CSS + '</style></head>',
            '<body><main id="top"><header class="hero">',
            '<p class="micro">业主审查 · 离线证据页</p><h1>图纸与清单审查结果</h1>',
            '<p class="lead">点一条结果，再点图纸对象或清单行。这里只提供可回查的定位，'
            '不嵌原图、不打开外部链接，也不是施工合规或结算依据。</p>',
            '<dl>' + _line("工具版本", report.get("version")) +
            _line("本次发行批次", report.get("issued_snapshot")) +
            _line("案例 SHA-256", sha if _is_sha(sha) else "", True) + '</dl>',
            '<p class="micro">' + ("发行案例已按独立摘要核对。" if trusted else
                                   "没有已核的独立发行摘要。页面不确认工程差异。") + '</p>',
            '<nav aria-label="审查分区" class="nav"><a href="#drawing">图纸审查</a>'
            '<a href="#boq">已有清单对图</a></nav></header>']
    for key, label in TITLES.items():
        rows, counts, skipped = _check_findings(report.get(key), key, trusted)
        _require(side in (key, "both") or not rows and not skipped, "unselected_track_has_findings")
        body.append(f'<section class="track" id="{key}"><h2>{label}</h2>')
        if not any(counts.values()):
            if key == "boq":
                note = ("本次只审图，未运行清单对图，不代表没有漏项。" if side == "drawing" else
                        "未运行清单对图，不代表已审或没有漏项。")
            else:
                note = "未运行独立图纸审查，不代表图面没有问题。"
            body.append(f'<p class="micro">{note}</p></section>')
            continue
        body.append('<div class="metrics">' + "".join(
            f'<span class="pill {cls}">{counts[flag]} · {word}</span>'
            for flag, (word, cls) in FLAGS.items()) + '</div>')
        if skipped:
            body.append(f'<p class="micro">另外 {skipped} 条未含在本次输出，不能说都已核。</p>')
        body.append('<ol class="index">')
        articles = []
        for i, f in enumerate(rows, 1):
            anchor = f"{key}-f{i}"
            title, article = _item(f, anchor, key)
            body.append(f'<li>{_badge(f["status"])} <a href="#{anchor}">{title}</a></li>')
            articles.append(article)
        body.extend(["</ol>", *articles, '<p><a href="#top">返回顶部</a></p></section>'])
    body.append('<footer>原文件及工作表须在授权设备按相同 SHA 回查。待核不是已通过，也不是漏项。'
                '不编清单，不套定额、取费、出控制价或裁决结算。</footer></main></body></html>')
    page = "\n".join(body) + "\n"
    _require(len(page.encode("utf-8")) <= MAX_HTML, "evidence_page_size_budget")
    return page


def cli(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("result", nargs="?", help="Captured owner review JSON from this authorized run; stdin if omitted")
    args = p.parse_args(argv)
    try:
        if args.result in ("-", None):
            data = sys.stdin.buffer.read(MAX_JSON + 1)
        else:
            with Path(args.result).open("rb") as fp:
                data = fp.read(MAX_JSON + 1)
        _require(0 < len(data) <= MAX_JSON, "json_size_budget")
        html = render_evidence_page(json_exact(data))
    except (OSError, InputError, EvidencePageError, TypeError, RecursionError) as exc:
        reason = str(exc) if isinstance(exc, (InputError, EvidencePageError)) else "invalid_or_unavailable_input"
        print("Evidence page not produced: " + reason, file=sys.stderr)
        return 2
    sys.stdout.buffer.write(html.encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(cli())
