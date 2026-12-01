"""图框信息检查：图名 / 图号 / 比例。

用途：
    从 DXF 的 TEXT / MTEXT 实体中用正则提取图框信息，核对每份图纸的
    图名、图号、比例是否齐全；多文件时核对同一图号的图名、比例是否一致。

输入约定：
    - 图纸为 DXF 文件（DWG 需先转 DXF），可一次传入多个文件。
    - 文本格式约定（正则，允许冒号缺失、允许中英文冒号）：
        图名：图名\\s*[:：]?\\s*(\\S+)
        图号：图号\\s*[:：]?\\s*(\\S+)
        比例：比例\\s*[:：]?\\s*1\\s*[:：/]\\s*(\\d+)
      例如 “图名：首层平面图”“图号：JZ-001”“比例：1:100”。
    - 每文件每字段只取首次匹配到的值；同一字段出现多次时不做一致性核对。

局限：
    - 只认 TEXT / MTEXT 实体中的文字；图框信息若在块内、属性文字
      （ATTRIB）或外部参照中，本脚本读不到，会记为缺失。
    - 正则按上述固定写法匹配，图名含空格或图号写法不同（如 “图纸编号”）
      时可能漏提，需要人工复核或调整正则。
    - 不校验图号、比例本身是否符合项目编号规则，只校验“有无”与“一致”。

用法：
    check_title_block.py 图纸1.dxf [图纸2.dxf ...] [--json]

退出码：
    0 = 全部通过；1 = 发现问题（字段缺失或多文件不一致）；
    2 = 文件/参数错误。
"""

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dwg_common import entity_text, iter_text_entities, load_dxf

# 字段 -> 正则（比例只取分母，输出时还原为 1:N 形式）
FIELD_PATTERNS = {
    "图名": re.compile(r"图名\s*[:：]?\s*(\S+)"),
    "图号": re.compile(r"图号\s*[:：]?\s*(\S+)"),
    "比例": re.compile(r"比例\s*[:：]?\s*1\s*[:：/]\s*(\d+)"),
}


def extract_title_info(doc):
    """从文档的全部文字实体中提取图名/图号/比例，返回 dict（缺失为 None）。"""
    found = {"图名": None, "图号": None, "比例": None}
    for entity in iter_text_entities(doc):
        text = entity_text(entity)
        for field, pattern in FIELD_PATTERNS.items():
            if found[field] is not None:
                continue
            match = pattern.search(text)
            if match:
                if field == "比例":
                    found[field] = f"1:{match.group(1)}"
                else:
                    found[field] = match.group(1)
        if all(found.values()):
            break
    return found


def check_files(paths):
    """检查多个文件，返回 (per_file 结果列表, 问题列表)。"""
    per_file = []
    issues = []
    for path in paths:
        doc = load_dxf(path)
        info = extract_title_info(doc)
        per_file.append({"file": path, "fields": info})
        for field in ("图名", "图号", "比例"):
            if info[field] is None:
                issues.append(f"{path}：缺失字段“{field}”")

    # 多文件一致性：同一图号的图名或比例不一致
    by_number = {}
    for item in per_file:
        number = item["fields"]["图号"]
        if number is None:
            continue
        by_number.setdefault(number, []).append(item)
    for number, items in by_number.items():
        titles = {i["fields"]["图名"] for i in items if i["fields"]["图名"]}
        scales = {i["fields"]["比例"] for i in items if i["fields"]["比例"]}
        if len(titles) > 1:
            files = "、".join(i["file"] for i in items)
            issues.append(
                f"图号 {number} 的图名不一致（{sorted(titles)}）：{files}"
            )
        if len(scales) > 1:
            files = "、".join(i["file"] for i in items)
            issues.append(
                f"图号 {number} 的比例不一致（{sorted(scales)}）：{files}"
            )
    return per_file, issues


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="检查 DXF 图纸的图名、图号、比例是否齐全、多文件是否一致。"
    )
    parser.add_argument("dxf", nargs="+", help="DXF 图纸文件，可传多个")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    args = parser.parse_args(argv)

    per_file, issues = check_files(args.dxf)
    passed = not issues

    if args.json:
        print(
            json.dumps(
                {"passed": passed, "files": per_file, "issues": issues},
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        for item in per_file:
            print(f"文件：{item['file']}")
            for field in ("图名", "图号", "比例"):
                value = item["fields"][field]
                print(f"  {field}：{value if value is not None else '（缺失）'}")
        if issues:
            print("问题：")
            for issue in issues:
                print(f"  - {issue}")
        else:
            print("结论：全部通过，图名、图号、比例齐全且一致。")

    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
