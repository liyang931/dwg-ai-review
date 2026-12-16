"""语义角色统计：按语义角色统计实体，只报告、不判死刑。

用途：
    读一个 DXF，按 scripts/semantic.py 的映射输出按语义角色的实体
    统计，并标记两类问题：
    (a) 未知图层实体（角色为“未知”的实体数与图层名清单）；
    (b) 违反图层约定者（0 层实体、不合规图层名，按
        layers.default.json 的既有约定判定，与 check_layers.py
        的 (a)(c) 两项口径一致）。

输入约定：
    - 图纸为 DXF 文件；配置文件为 JSON，默认用本目录下的
      layers.default.json（roles 映射表与图层命名约定共用同一文件）。
    - 只统计模型空间的实体；块定义内的实体不计入。

退出码：
    0 = 恒为通过并打印统计（本脚本只报告、不判死刑；问题数 > 0 时
    打印警告清单，不用非零退出码把警告变成硬失败）；
    2 = 文件/参数错误（图纸不存在或无法解析、配置文件缺失或非法）。

TODO（不许假装完成）：
    - 如需把警告判为问题，请加 --strict 选项（警告数 > 0 时退出码 1）。

用法：
    check_semantics.py 图纸.dxf [--config layers.default.json] [--json]

示例：
    check_semantics.py tests/fixtures/semantics.dxf
    check_semantics.py tests/fixtures/semantics.dxf --json
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from check_input_gates import check_input_gates, summarize_input_gates
from check_layers import load_config as load_layer_config
from dwg_common import load_dxf, first_opaque
from engineering_graph import inspect_engineering
from component_views import inspect_components
from semantic import (
    UNKNOWN,
    load_roles_config,
    classify_drawing,
    classify_entity,
    unknown_layer_names,
)

DEFAULT_CONFIG = Path(__file__).resolve().parent / "layers.default.json"


def check_semantics(doc, roles_config, layer_patterns, allowed_exact):
    """对已读入的文档做语义统计与两类问题标记，返回结果 dict。"""
    role_counts = classify_drawing(doc, roles_config)
    unknown_layers = unknown_layer_names(doc, roles_config)
    unknown_count = role_counts.get(UNKNOWN, 0)
    unknown_signatures = Counter(
        (entity.dxf.layer, entity.dxftype())
        for entity in doc.modelspace() if classify_entity(entity, roles_config) == UNKNOWN
    )

    # (b) 违反图层约定：0 层实体数；不合规图层名（0 层已由 0 层项
    # 覆盖，不重复记；Defpoints 层名本身符合命名规则，不另记）。
    zero_layer_count = 0
    for entity in doc.modelspace():
        if entity.dxf.layer == "0":
            zero_layer_count += 1
    noncompliant_layers = []
    for layer in doc.layers:
        name = layer.dxf.name
        if name in ("0", "Defpoints"):
            continue
        if name in allowed_exact:
            continue
        if any(pattern.search(name) for pattern in layer_patterns):
            continue
        noncompliant_layers.append(name)

    warnings = []
    if unknown_count:
        warnings.append(
            f"未知图层实体 {unknown_count} 个，涉及图层："
            + "、".join(unknown_layers)
        )
    if zero_layer_count:
        warnings.append(f"0 层上有 {zero_layer_count} 个模型空间实体")
    if noncompliant_layers:
        warnings.append(
            "图层名不符合命名规则：" + "、".join(noncompliant_layers)
        )

    return {
        "passed": True,  # 只报告、不判死刑，恒为通过
        "role_counts": role_counts,
        "unknown_count": unknown_count,
        "unknown_layers": unknown_layers,
        "unknown_signatures": [
            {"layer": layer, "entity_type": entity_type, "count": count}
            for (layer, entity_type), count in unknown_signatures.most_common(30)
        ],
        "unknown_signature_count": len(unknown_signatures),
        "recognition_basis": "model_space_layer_and_block_names_only",
        "zero_layer_count": zero_layer_count,
        "noncompliant_layers": noncompliant_layers,
        "warnings": warnings,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="按语义角色统计 DXF 实体并标记未知图层实体与违反"
        "图层约定者（只报告、不判死刑，退出码恒为 0）。"
    )
    parser.add_argument("dxf", help="DXF 图纸文件")
    parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG),
        help="配置文件（默认 scripts/layers.default.json）",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    parser.add_argument("--with-input-quality", action="store_true",
                        help="JSON 同时输出输入门禁；共用一次 DXF 解析")
    parser.add_argument("--engineering-details", action="store_true",
                        help="JSON 包含每个顶层图元及完整关联候选，适用于本地复核")
    args = parser.parse_args(argv)
    if args.with_input_quality and not args.json:
        parser.error("--with-input-quality requires --json")

    roles_config = load_roles_config(args.config)
    layer_patterns, allowed_exact = load_layer_config(args.config)
    doc = load_dxf(args.dxf)
    opaque = first_opaque(doc)
    if opaque:
        # Do not assign layer-based roles to opaque records or lose the locator.
        if not args.json:
            print("待核实：" + opaque, file=sys.stderr)
            return 2
        pending = {"screening_status": "UNKNOWN", "compliance_status": "UNKNOWN",
                   "reason": opaque}
        if args.with_input_quality:
            pending = {"input_quality": summarize_input_gates(check_input_gates(doc)),
                       "semantics": pending}
        print(json.dumps(pending, ensure_ascii=False, indent=2))
        return 0  # input inventory only; the semantic result is explicitly UNKNOWN
    result = check_semantics(
        doc, roles_config, layer_patterns, allowed_exact
    )

    if args.json:
        result["engineering_graph"] = inspect_engineering(doc, args.engineering_details)
        result["component_views"] = inspect_components(doc, args.engineering_details)
        if args.with_input_quality:
            result = {"input_quality": summarize_input_gates(check_input_gates(doc)),
                      "semantics": {key: value for key, value in result.items()
                                    if key not in ("warnings", "passed")}}
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"图纸：{args.dxf}（配置：{args.config}）")
        print("语义角色统计（模型空间）：")
        for role, count in result["role_counts"].items():
            print(f"  {role}：{count} 个实体")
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
