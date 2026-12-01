"""门窗数量核对：图纸 INSERT 图块数量 vs 明细表 CSV。

用途：
    统计 DXF 中门、窗图块的插入数量，按图块名分组计数，再与用户提供
    的门窗明细表 CSV 逐编号对比，找出三类差异：
    明细表有、图纸无；图纸有、明细表无；数量不一致。

输入约定：
    - 图纸为 DXF 文件；门、窗靠 INSERT 图块名识别，默认门正则 ^M\\d、
      窗正则 ^C\\d，可用 --door-pattern / --window-pattern 覆盖。
    - 明细表为 CSV，表头必须含“编号”和“数量”两列（允许 UTF-8 BOM、
      允许列名与单元格首尾空格）；数量列须为整数；编号不可重复。

局限：
    - 只统计模型空间的 INSERT 实体；块内嵌套的门窗图块不计入。
    - 只按图块名分组，不校验图块的实际几何尺寸与开启方向；
      同名图块尺寸不同时会被合并计数，需人工复核。
    - 不校验 CSV 中编号本身是否符合项目命名规则。

用法：
    check_door_schedule.py 图纸.dxf 明细表.csv
        [--door-pattern '^M\\d'] [--window-pattern '^C\\d'] [--json]

退出码：
    0 = 全部通过；1 = 发现问题（数量差异）；
    2 = 文件/参数错误（DXF 读失败、CSV 表头缺失、数量非整数、编号重复等）。
"""

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dwg_common import iter_inserts, load_dxf


def count_blocks(doc, door_pattern, window_pattern):
    """统计图纸中门、窗图块的插入数量，返回 {图块名: 数量}。"""
    door_re = re.compile(door_pattern)
    window_re = re.compile(window_pattern)
    counts = Counter()
    for insert in iter_inserts(doc):
        name = insert.dxf.name
        if door_re.search(name) or window_re.search(name):
            counts[name] += 1
    return dict(counts)


def read_schedule(csv_path):
    """读取明细表 CSV，返回 {编号: 数量}；表头或内容非法时退出码 2。"""
    try:
        handle = open(csv_path, newline="", encoding="utf-8-sig")
    except OSError as exc:
        print(f"错误：无法读取明细表 {csv_path}：{exc}", file=sys.stderr)
        sys.exit(2)
    with handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            print(f"错误：明细表 {csv_path} 为空，无表头。", file=sys.stderr)
            sys.exit(2)
        columns = {name.strip(): name for name in reader.fieldnames if name}
        for required in ("编号", "数量"):
            if required not in columns:
                print(
                    f"错误：明细表 {csv_path} 的表头缺少“{required}”列，"
                    f"现有表头：{reader.fieldnames}。",
                    file=sys.stderr,
                )
                sys.exit(2)
        schedule = {}
        for line_no, row in enumerate(reader, start=2):
            number = (row[columns["编号"]] or "").strip()
            raw_qty = (row[columns["数量"]] or "").strip()
            if not number:
                continue  # 空行跳过
            if number in schedule:
                print(
                    f"错误：明细表 {csv_path} 第 {line_no} 行编号 {number} 重复。",
                    file=sys.stderr,
                )
                sys.exit(2)
            try:
                quantity = int(raw_qty)
            except ValueError:
                print(
                    f"错误：明细表 {csv_path} 第 {line_no} 行编号 {number} "
                    f"的数量不是整数：{raw_qty!r}。",
                    file=sys.stderr,
                )
                sys.exit(2)
            schedule[number] = quantity
    return schedule


def compare(drawing_counts, schedule):
    """逐编号对比，返回问题列表。"""
    issues = []
    for number, qty in sorted(schedule.items()):
        if number not in drawing_counts:
            issues.append(f"明细表有、图纸无：{number}（明细表数量 {qty}）")
        elif drawing_counts[number] != qty:
            issues.append(
                f"数量不一致：{number}（图纸 {drawing_counts[number]}，"
                f"明细表 {qty}）"
            )
    for number in sorted(drawing_counts):
        if number not in schedule:
            issues.append(
                f"图纸有、明细表无：{number}（图纸数量 {drawing_counts[number]}）"
            )
    return issues


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="核对 DXF 图纸中门窗图块数量与明细表 CSV 是否一致。"
    )
    parser.add_argument("dxf", help="DXF 图纸文件")
    parser.add_argument("csv", help="门窗明细表 CSV 文件")
    parser.add_argument(
        "--door-pattern", default=r"^M\d", help="门图块名正则（默认 ^M\\d）"
    )
    parser.add_argument(
        "--window-pattern", default=r"^C\d", help="窗图块名正则（默认 ^C\\d）"
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    args = parser.parse_args(argv)

    try:
        re.compile(args.door_pattern)
        re.compile(args.window_pattern)
    except re.error as exc:
        print(f"错误：正则表达式非法：{exc}", file=sys.stderr)
        return 2

    doc = load_dxf(args.dxf)
    drawing_counts = count_blocks(doc, args.door_pattern, args.window_pattern)
    schedule = read_schedule(args.csv)
    issues = compare(drawing_counts, schedule)
    passed = not issues

    if args.json:
        print(
            json.dumps(
                {
                    "passed": passed,
                    "drawing_counts": drawing_counts,
                    "schedule": schedule,
                    "issues": issues,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"图纸：{args.dxf}，明细表：{args.csv}")
        print("图纸门窗数量（按图块名）：")
        for name in sorted(drawing_counts):
            print(f"  {name}：{drawing_counts[name]}")
        print("明细表数量：")
        for name in sorted(schedule):
            print(f"  {name}：{schedule[name]}")
        if issues:
            print("问题：")
            for issue in issues:
                print(f"  - {issue}")
        else:
            print("结论：全部通过，图纸数量与明细表一致。")

    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
