"""图层合规检查：0 层实体、Defpoints 层实体、图层命名、空图层。

用途：
    按配置文件核对 DXF 图层的合规情况，共四项检查：
    (a) 块定义之外的实体落在 0 层（记问题）；
    (b) 实体落在 Defpoints 层（记问题）；
    (c) 图层名不匹配任何 allowed_patterns 且不在 allowed_exact 中（记问题）；
    (d) 空图层（记警告，不影响退出码）。

输入约定：
    - 图纸为 DXF 文件；配置文件为 JSON，含 allowed_patterns（正则列表）
      与 allowed_exact（精确图层名列表），默认用本目录下的
      layers.default.json。
    - (a)(b) 只统计模型空间的实体；块定义内的实体不计入 (a)，
      因为块内实体常用 0 层以继承块参照的图层特性。

局限：
    - 空图层的判定统计模型空间与全部块定义内的实体；只在布局
      （图纸空间）中使用的图层仍可能被判为空，请人工复核。
    - (c) 只校验图层名是否符合命名规则，不校验图层颜色、线型、
      打印设置等其他图层属性。
    - 警告（空图层）不影响退出码；如需把空图层也判为问题，
      请改配置或在后续版本中增加 --strict 选项（TODO）。

用法：
    check_layers.py 图纸.dxf [--config layers.default.json] [--json]

退出码：
    0 = 全部通过（空图层警告不计入）；1 = 发现问题；
    2 = 文件/参数错误（配置文件缺失或非法等）。
"""

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dwg_common import load_dxf

DEFAULT_CONFIG = Path(__file__).resolve().parent / "layers.default.json"


def load_config(config_path):
    """读取图层配置文件，返回 (compiled_patterns, allowed_exact 集合)。"""
    try:
        with open(config_path, encoding="utf-8") as handle:
            config = json.load(handle)
    except OSError as exc:
        print(f"错误：无法读取配置文件 {config_path}：{exc}", file=sys.stderr)
        sys.exit(2)
    except json.JSONDecodeError as exc:
        print(f"错误：配置文件 {config_path} 不是合法 JSON：{exc}",
              file=sys.stderr)
        sys.exit(2)
    patterns = []
    for pattern in config.get("allowed_patterns", []):
        try:
            patterns.append(re.compile(pattern))
        except re.error as exc:
            print(f"错误：配置文件中正则非法 {pattern!r}：{exc}",
                  file=sys.stderr)
            sys.exit(2)
    return patterns, set(config.get("allowed_exact", []))


def count_layer_usage(doc):
    """统计每个图层在模型空间与块定义内的实体数，返回 Counter。

    布局块（*Model_Space、*Paper_Space 等）不计入，避免图纸空间的
    视口等实体干扰“空图层”判定。
    """
    usage = Counter()
    for entity in doc.modelspace():
        usage[entity.dxf.layer] += 1
    for block in doc.blocks:
        if block.name.startswith("*"):
            continue
        for entity in block:
            usage[entity.dxf.layer] += 1
    return usage


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="按配置文件检查 DXF 图层合规情况（0 层、Defpoints、命名、空图层）。"
    )
    parser.add_argument("dxf", help="DXF 图纸文件")
    parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG),
        help="图层配置文件（默认 scripts/layers.default.json）",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    args = parser.parse_args(argv)

    patterns, allowed_exact = load_config(args.config)
    doc = load_dxf(args.dxf)
    usage = count_layer_usage(doc)

    issues = []
    warnings = []

    # (a) 块定义之外的实体落在 0 层；(b) 实体落在 Defpoints 层
    zero_layer_count = 0
    defpoints_count = 0
    for entity in doc.modelspace():
        layer = entity.dxf.layer
        if layer == "0":
            zero_layer_count += 1
        elif layer == "Defpoints":
            defpoints_count += 1
    if zero_layer_count:
        issues.append(
            f"0 层上有 {zero_layer_count} 个模型空间实体（块定义之外）"
        )
    if defpoints_count:
        issues.append(f"Defpoints 层上有 {defpoints_count} 个实体")

    # (c) 图层名不匹配任何允许规则（0 层与 Defpoints 层已由 (a)(b) 覆盖）
    for layer in doc.layers:
        name = layer.dxf.name
        if name in ("0", "Defpoints"):
            continue
        if name in allowed_exact:
            continue
        if any(pattern.search(name) for pattern in patterns):
            continue
        issues.append(
            f"图层名 {name!r} 不符合命名规则（未匹配任何 allowed_patterns，"
            "也不在 allowed_exact 中）"
        )

    # (d) 空图层（警告）；0 与 Defpoints 为 AutoCAD 系统图层，恒存在，
    # 空着是正常状态，不警告
    for layer in doc.layers:
        name = layer.dxf.name
        if name in ("0", "Defpoints"):
            continue
        if usage.get(name, 0) == 0:
            warnings.append(f"空图层：{name}")

    passed = not issues

    if args.json:
        print(
            json.dumps(
                {
                    "passed": passed,
                    "layer_usage": dict(usage),
                    "warnings": warnings,
                    "issues": issues,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"图纸：{args.dxf}（配置：{args.config}）")
        print("图层使用情况：")
        for layer in doc.layers:
            print(f"  {layer.dxf.name}：{usage.get(layer.dxf.name, 0)} 个实体")
        if warnings:
            print("警告：")
            for warning in warnings:
                print(f"  - {warning}")
        if issues:
            print("问题：")
            for issue in issues:
                print(f"  - {issue}")
        else:
            print("结论：全部通过，未发现图层问题。")

    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
