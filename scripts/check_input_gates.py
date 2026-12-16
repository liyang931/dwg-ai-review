"""输入门禁：DXF 输入质量检查，只报告、不判死刑。

用途：
    在审图前先对输入 DXF 做一次质量摸底，共六项检查：
    (a) 单位（INSUNITS，约定为毫米，代码 4）；
    (b) 外部参照（XREF 依赖：外部参照块定义数与模型空间引用数）；
    (c) 代理实体（ACAD_PROXY_ENTITY 计数）；
    (d) 块嵌套深度（最大嵌套层数；模型空间 INSERT 一层计 1）；
    (e) 模型空间 / 图纸空间实体数；
    (f) 重复图元（同类型同几何，容差内判重；默认容差 1mm）。

输入约定：
    - 图纸为 DXF 文件；单位约定为毫米（INSUNITS = 4），
      与 dwg_common.load_dxf 的约定一致。
    - (f) 只覆盖 LINE / CIRCLE / ARC / POINT / INSERT /
      LWPOLYLINE 六类几何实体；重复判定只看类型与几何，
      不看图层（同几何不同图层仍算一组重复，由人工复核）。

退出码：
    0 = 恒为通过并打印每项结果（本脚本只报告、不判死刑）；
    2 = 文件/参数错误（图纸不存在或无法解析等）。

TODO（不许假装完成）：
    - (b) 只统计外部参照块定义与引用数，不核对被引文件在磁盘上
      是否存在、路径是否可达（须结合项目文件目录复核）。
    - (c) 只计数代理实体，不解析其内部数据（代理对象内容须在
      原生 CAD 中打开核对）。
    - (d) 块嵌套深度的告警阈值尚未定（本版只报告数值，不告警）；
      动态块不展开，只计块定义引用链。
    - (f) TEXT / MTEXT / SPLINE 等类型暂未纳入重复判定；
      容差取整用分桶近似，边界附近的近似重复可能漏判或多判。

用法：
    check_input_gates.py 图纸.dxf [--tolerance 1.0] [--json]

示例：
    check_input_gates.py tests/fixtures/gates.dxf
    check_input_gates.py tests/fixtures/gates.dxf --tolerance 0.1 --json
"""

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dwg_common import MM_INSUNITS, load_dxf, first_opaque

# INSUNITS 单位代码 → 中文名（只列常用代码，未列出的代码按原值报告）。
INSUNITS_NAMES = {
    0: "未指定",
    1: "英寸",
    2: "英尺",
    3: "英里",
    4: "毫米",
    5: "厘米",
    6: "米",
    7: "千米",
    8: "微英寸",
    9: "密耳",
    10: "码",
    11: "埃",
    12: "纳米",
    13: "微米",
    14: "分米",
    15: "十米",
    16: "百米",
    17: "吉米",
    18: "天文单位",
    19: "光年",
    20: "秒差距",
}

# (f) 重复判定覆盖的实体类型。
DUPLICATE_TYPES = ("LINE", "CIRCLE", "ARC", "POINT", "INSERT", "LWPOLYLINE")


def _round(value, tolerance):
    """按容差分桶取整：同一桶内的坐标视为同一位置。"""
    return round(value / tolerance)


def _point_key(point, tolerance):
    return tuple(_round(v, tolerance) for v in (point.x, point.y, point.z))


def geometry_key(entity, tolerance):
    """返回实体的几何键（类型，几何），容差内同几何者键相同。

    不支持的类型返回 None（不参与重复判定）。
    """
    dxftype = entity.dxftype()
    if dxftype == "LINE":
        start = _point_key(entity.dxf.start, tolerance)
        end = _point_key(entity.dxf.end, tolerance)
        # 起终点互换仍为同一线段，排序后作键
        return (dxftype, tuple(sorted((start, end))))
    if dxftype == "CIRCLE":
        return (
            dxftype,
            _point_key(entity.dxf.center, tolerance),
            _round(entity.dxf.radius, tolerance),
        )
    if dxftype == "ARC":
        return (
            dxftype,
            _point_key(entity.dxf.center, tolerance),
            _round(entity.dxf.radius, tolerance),
            round(entity.dxf.start_angle / 0.1),
            round(entity.dxf.end_angle / 0.1),
        )
    if dxftype == "POINT":
        return (dxftype, _point_key(entity.dxf.location, tolerance))
    if dxftype == "INSERT":
        return (
            dxftype,
            entity.dxf.name,
            _point_key(entity.dxf.insert, tolerance),
            _round(entity.dxf.xscale, tolerance),
            _round(entity.dxf.yscale, tolerance),
            round(entity.dxf.rotation / 0.1),
        )
    if dxftype == "LWPOLYLINE":
        points = tuple(
            (_round(p[0], tolerance), _round(p[1], tolerance))
            for p in entity.get_points(format="xy")
        )
        return (dxftype, points, bool(entity.closed))
    return None


def find_duplicates(doc, tolerance):
    """返回重复图元组列表，每组为 {type, count, layers}。

    只统计模型空间；每组 count >= 2，extra（多余份数）= count - 1。
    """
    groups = defaultdict(list)
    for entity in doc.modelspace():
        key = geometry_key(entity, tolerance)
        if key is None:
            continue
        groups[key].append(entity.dxf.layer)
    result = []
    for key, layers in groups.items():
        if len(layers) >= 2:
            result.append(
                {
                    "type": key[0],
                    "count": len(layers),
                    "layers": sorted(set(layers)),
                }
            )
    result.sort(key=lambda g: (-g["count"], g["type"]))
    return result


def find_xrefs(doc):
    """返回 (外部参照块定义清单, 模型空间引用数)。

    清单每项为 {name, path}；外部参照按 BLOCK.dxf.flags 的
    XREF 位（4 = 附着，8 = 覆盖）判定，与 ezdxf 的
    BlockRecord.is_xref 口径一致。
    """
    xref_blocks = []
    for block in doc.blocks:
        if block.name.startswith("*"):
            continue
        try:
            is_xref = block.block_record.is_xref
        except Exception:
            is_xref = False
        if not is_xref:
            continue
        try:
            path = block.block.dxf.xref_path
        except Exception:
            path = ""
        xref_blocks.append({"name": block.name, "path": path})
    xref_names = {item["name"] for item in xref_blocks}
    xref_inserts = 0
    for entity in doc.modelspace():
        if entity.dxftype() == "INSERT" and entity.dxf.name in xref_names:
            xref_inserts += 1
    return xref_blocks, xref_inserts


def count_proxy_entities(doc):
    """Count proxies once per stored entity, including layouts and anonymous blocks."""
    return sum(entity.dxftype() == "ACAD_PROXY_ENTITY"
               for block in doc.blocks for entity in block)


def max_nesting_depth(doc):
    """返回 (最大嵌套层数, 最深的顶层块名, 是否存在循环引用)。

    模型空间 INSERT 一层计 1；块内再套一层 INSERT 加 1。
    循环引用不展开，记入 cyclic 并按无环分支计算深度。
    """
    refs = {}
    for block in doc.blocks:
        if block.name.startswith("*"):
            continue
        names = set()
        for entity in block:
            if entity.dxftype() == "INSERT":
                names.add(entity.dxf.name)
        refs[block.name] = names

    memo = {}
    cyclic = set()

    def block_depth(name, stack):
        """块定义自身的嵌套深度：无内嵌 INSERT 为 0。"""
        if name in memo:
            return memo[name]
        if name in stack:
            cyclic.update(stack)
            return None
        stack = stack | {name}
        children = [
            block_depth(child, stack) for child in refs.get(name, set())
        ]
        children = [c for c in children if c is not None]
        depth = 0 if not children else 1 + max(children)
        memo[name] = depth
        return depth

    max_depth = 0
    deepest_block = ""
    for entity in doc.modelspace():
        if entity.dxftype() != "INSERT":
            continue
        depth = block_depth(entity.dxf.name, set())
        if depth is None:
            continue
        total = 1 + depth
        if total > max_depth:
            max_depth = total
            deepest_block = entity.dxf.name
    return max_depth, deepest_block, bool(cyclic)


def check_input_gates(doc, tolerance=1.0):
    """对已读入的文档做六项门禁检查，返回结果 dict。"""
    insunits = doc.header.get("$INSUNITS", 0)
    unit_name = INSUNITS_NAMES.get(insunits, f"未知代码 {insunits}")
    xref_blocks, xref_inserts = find_xrefs(doc)
    proxy_count = count_proxy_entities(doc)
    opaque = first_opaque(doc)
    nesting_depth, deepest_block, cyclic = max_nesting_depth(doc)
    modelspace_count = len(doc.modelspace())
    paper_layouts = [{"layout": layout.name, "entity_count": len(layout)}
                     for layout in doc.layouts if not layout.is_modelspace]
    paperspace_count = sum(layout["entity_count"] for layout in paper_layouts)
    duplicates = find_duplicates(doc, tolerance)
    duplicate_extra = sum(group["count"] - 1 for group in duplicates)

    warnings = []
    if insunits != MM_INSUNITS:
        warnings.append(
            f"单位不是毫米：INSUNITS={insunits}（{unit_name}），"
            "本工具按毫米数值量测，请先确认图纸单位"
        )
    if xref_blocks:
        names = "、".join(item["name"] for item in xref_blocks)
        warnings.append(
            f"存在 {len(xref_blocks)} 个外部参照块定义：{names}；"
            f"模型空间引用 {xref_inserts} 处"
        )
    if opaque:
        warnings.append(opaque)
    if proxy_count:
        warnings.append(f"存在 {proxy_count} 个代理实体（ACAD_PROXY_ENTITY）")
    if cyclic:
        warnings.append("块定义中存在循环引用，嵌套深度按无环分支计算")
    if duplicates:
        warnings.append(
            f"存在 {len(duplicates)} 组重复图元，"
            f"多余 {duplicate_extra} 个实体"
        )

    return {
        # Exit zero indicates a completed report, never engineering approval.
        "passed": None if opaque or proxy_count or xref_blocks or cyclic or insunits != MM_INSUNITS else True,
        "compliance_status": "UNKNOWN",
        "opaque_first": opaque,
        "insunits": insunits,
        "unit_name": unit_name,
        "xref_blocks": xref_blocks,
        "xref_definition_count": len(xref_blocks),
        "xref_inserts": xref_inserts,
        "proxy_entities": proxy_count,
        "max_nesting_depth": nesting_depth,
        "deepest_block": deepest_block,
        "cyclic_block_reference": cyclic,
        "modelspace_entities": modelspace_count,
        "paperspace_entities": paperspace_count,
        "paper_layout_count": len(paper_layouts),
        "paper_layouts": paper_layouts,
        "duplicate_groups": duplicates,
        "duplicate_extra": duplicate_extra,
        "warnings": warnings,
    }


def summarize_input_gates(result):
    return {key: result[key] for key in ("insunits", "unit_name", "xref_inserts", "opaque_first",
            "xref_definition_count", "proxy_entities", "max_nesting_depth", "cyclic_block_reference",
            "modelspace_entities", "paperspace_entities", "paper_layout_count", "paper_layouts",
            "duplicate_extra")}


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="检查 DXF 输入质量（单位、外部参照、代理实体、块嵌套"
        "深度、空间实体数、重复图元），只报告、不判死刑，退出码恒为 0。"
    )
    parser.add_argument("dxf", help="DXF 图纸文件")
    parser.add_argument(
        "--tolerance",
        type=float,
        default=1.0,
        help="重复判定容差（毫米），默认 1.0",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    parser.add_argument("--summary", action="store_true", help="JSON 摘要，省略路径与重复明细")
    args = parser.parse_args(argv)

    doc = load_dxf(args.dxf)
    result = check_input_gates(doc, tolerance=args.tolerance)

    if args.json:
        if args.summary:
            result = summarize_input_gates(result)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"图纸：{args.dxf}（重复判定容差 {args.tolerance}mm）")
        print(
            f"  单位：INSUNITS={result['insunits']}"
            f"（{result['unit_name']}）"
        )
        print(
            f"  外部参照：{len(result['xref_blocks'])} 个块定义，"
            f"模型空间引用 {result['xref_inserts']} 处"
        )
        for item in result["xref_blocks"]:
            print(f"    - {item['name']}（路径：{item['path']}）")
        print(f"  代理实体：{result['proxy_entities']} 个")
        print(
            f"  块嵌套深度：最大 {result['max_nesting_depth']} 层"
            + (
                f"（最深顶层块：{result['deepest_block']}）"
                if result["deepest_block"]
                else ""
            )
        )
        if result["cyclic_block_reference"]:
            print("  块循环引用：存在")
        print(
            f"  实体数：模型空间 {result['modelspace_entities']} 个，"
            f"图纸空间 {result['paperspace_entities']} 个"
        )
        print(
            f"  重复图元：{len(result['duplicate_groups'])} 组，"
            f"多余 {result['duplicate_extra']} 个实体"
        )
        for group in result["duplicate_groups"]:
            print(
                f"    - {group['type']} x{group['count']}，"
                f"图层：{'、'.join(group['layers'])}"
            )
        if result["warnings"]:
            print("警告：")
            for warning in result["warnings"]:
                print(f"  - {warning}")
        else:
            print("未发现警告。")
        print(
            "结论：检查完成（只报告、不判死刑，退出码恒为 0）。"
            f"共 {len(result['warnings'])} 条警告。"
        )

    return 0


if __name__ == "__main__":
    sys.exit(main())
