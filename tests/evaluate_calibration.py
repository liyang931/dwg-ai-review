"""3#厂房审图校准回归评估脚本（只用 Python 标准库）。

读 tests/claims.jsonl（22 条核对结果回归集）与 rules/rules.jsonl
（已验证条文库），输出结果分布、条文号准确率、原因聚合、
未知率，并做回归检查：result 为“成立”的条目，其条文在
rules.jsonl 中必须为 verified，否则非零退出。

运行方式（仓库根目录）：
    python3 tests/evaluate_calibration.py
    python3 tests/evaluate_calibration.py --output tests/EVALUATE_OUTPUT.txt
    python3 tests/evaluate_calibration.py --help

退出码：0 回归检查通过；1 回归检查失败；2 输入文件缺失或格式错误。

对 rules.jsonl 的约定（由 rules/ 任务按此约定建库）：
  每行一个 JSON，至少含标准、条文号与核实状态，字段名兼容以下别名：
    标准：standard / std / 标准号
    条文号：clause / clause_no / clause_number / 条文号
    状态：status / verification / verified / state
  状态判定为 verified：布尔 true，或字符串含 "verif"（不区分大小写），
  或为 "verified" / "已核实" / "已验证" / "通过"。
  未按约定建库时，本脚本只报告未命中，不编造规则数据。

条文号比对：standard＋clause 归一化比对，忽略空格与全半角差异
（NFKC 归一化并去空白）；另设回退比对：去掉标准号后的（2018年版）
等版本括号后缀、条文号只比数字部分（如 3.7.4），以兼容
rules.jsonl 中“表 3.7.4”与“§3.7.4”等写法差异。
"""

import argparse
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_CLAIMS = HERE / "claims.jsonl"
DEFAULT_RULES = HERE.parent / "rules" / "rules.jsonl"

RESULTS = ("成立", "部分成立", "需复核", "不成立")

STANDARD_KEYS = ("standard", "std", "标准号", "标准")
CLAUSE_KEYS = ("clause", "clause_no", "clause_number", "条文号", "条文")
STATUS_KEYS = ("status", "verification", "verified", "state", "结论")

VERIFIED_STRINGS = {"verified", "已核实", "已验证", "通过", "true", "yes"}


def norm(text):
    """归一化：NFKC（全角转半角）后去掉全部空白字符。"""
    if text is None:
        return ""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text)))


def standard_base(text):
    """去掉标准号后的版本括号后缀，如（2018年版），再归一化。"""
    if text is None:
        return ""
    s = unicodedata.normalize("NFKC", str(text))
    s = re.sub(r"[（(][^）)]*[）)]", "", s)
    return re.sub(r"\s+", "", s)


def clause_digits(text):
    """条文号的数字部分，如 '§3.7.4' -> '3.7.4'，无数字则返回 ''。"""
    if text is None:
        return ""
    m = re.search(r"\d+(?:\.\d+)*", unicodedata.normalize("NFKC", str(text)))
    return m.group(0) if m else ""


def pick(obj, keys):
    """按别名顺序取第一个存在的字段值。"""
    for key in keys:
        if key in obj and obj[key] is not None:
            return obj[key]
    return None


def is_verified(status):
    """判定一条规则记录是否为 verified。"""
    if status is True:
        return True
    if isinstance(status, str):
        s = status.strip().lower()
        return s in VERIFIED_STRINGS or "verif" in s
    return False


def load_jsonl(path, what):
    """读 JSONL，每行一个对象；文件缺失或解析失败时报错退出 2。"""
    if not path.is_file():
        print(f"错误：{what}不存在：{path}", file=sys.stderr)
        sys.exit(2)
    records = []
    with open(path, encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                print(f"错误：{path} 第 {lineno} 行不是合法 JSON：{exc}",
                      file=sys.stderr)
                sys.exit(2)
            if not isinstance(obj, dict):
                print(f"错误：{path} 第 {lineno} 行不是 JSON 对象",
                      file=sys.stderr)
                sys.exit(2)
            records.append(obj)
    return records


def build_rule_index(rules):
    """建两级索引：精确（标准＋条文号）与回退（标准基号＋条文数字）。"""
    exact = {}
    fallback = {}
    for rule in rules:
        std = pick(rule, STANDARD_KEYS)
        clause = pick(rule, CLAUSE_KEYS)
        verified = is_verified(pick(rule, STATUS_KEYS))
        if std is None or clause is None:
            continue
        exact.setdefault((norm(std), norm(clause)), verified)
        key = (standard_base(std), clause_digits(clause))
        if key[0] and key[1]:
            # 同一条文出现多条记录时，任一 verified 即视为 verified。
            fallback[key] = fallback.get(key, False) or verified
    return exact, fallback


def lookup(exact, fallback, standard, clause):
    """查一条主张的条文是否在规则库中，返回 (命中, 是否 verified)。"""
    key = (norm(standard), norm(clause))
    if key in exact:
        return True, exact[key]
    key2 = (standard_base(standard), clause_digits(clause))
    if key2[0] and key2[1] and key2 in fallback:
        return True, fallback[key2]
    return False, False


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="评估 3#厂房审图校准回归集（claims.jsonl 对 rules.jsonl）。"
    )
    parser.add_argument(
        "--claims", default=str(DEFAULT_CLAIMS),
        help="回归集路径，默认 tests/claims.jsonl",
    )
    parser.add_argument(
        "--rules", default=str(DEFAULT_RULES),
        help="已验证条文库路径，默认 rules/rules.jsonl",
    )
    parser.add_argument(
        "--output", default=None,
        help="把运行输出同时写入指定文件，如 tests/EVALUATE_OUTPUT.txt",
    )
    args = parser.parse_args(argv)

    claims = load_jsonl(Path(args.claims), "回归集 claims.jsonl")
    rules = load_jsonl(Path(args.rules), "条文库 rules.jsonl")
    exact, fallback = build_rule_index(rules)

    lines = []
    lines.append("3#厂房审图校准回归评估")
    lines.append(f"回归集：{args.claims}（{len(claims)} 条）")
    lines.append(f"条文库：{args.rules}（{len(rules)} 条）")
    lines.append("")

    # 1. 结果分布
    dist = Counter(c.get("result") for c in claims)
    lines.append("一、结果分布")
    for result in RESULTS:
        lines.append(f"  {result}：{dist.get(result, 0)} 条")
    unknown_results = [c.get("id") for c in claims
                       if c.get("result") not in RESULTS]
    if unknown_results:
        lines.append(f"  未知结果值：{', '.join(unknown_results)}")
    if len(claims) != 22:
        lines.append(f"  警告：回归集共 {len(claims)} 条，预期 22 条")
    lines.append("")

    # 2. 条文号准确率（仅统计 clause 非空的主张）
    with_clause = [c for c in claims if c.get("clause")]
    unmatched = []
    for claim in with_clause:
        hit, _ = lookup(exact, fallback,
                        claim.get("standard"), claim.get("clause"))
        if not hit:
            unmatched.append(claim)
    hit_count = len(with_clause) - len(unmatched)
    accuracy = (hit_count / len(with_clause) * 100) if with_clause else 0.0
    lines.append("二、条文号准确率（standard＋clause 归一化比对，忽略空格与全半角差异）")
    lines.append(f"  待查条文：{len(with_clause)} 条，命中：{hit_count} 条，"
                 f"准确率：{accuracy:.1f}%")
    if unmatched:
        lines.append("  未命中清单：")
        for claim in unmatched:
            lines.append(f"    - {claim.get('id')}："
                         f"{claim.get('standard')} {claim.get('clause')}")
    else:
        lines.append("  未命中清单：无")
    lines.append("")

    # 3. 原因聚合
    causes = Counter(c.get("cause") for c in claims)
    lines.append("三、原因聚合")
    for cause, count in causes.most_common():
        lines.append(f"  {cause}：{count} 条")
    lines.append("")

    # 4. 未知率
    need_review = [c for c in claims if c.get("result") == "需复核"]
    null_clause = [c for c in claims if not c.get("clause")]
    total = len(claims) or 1
    lines.append("四、未知率")
    lines.append(f"  需复核占比：{len(need_review)}/{len(claims)} "
                 f"= {len(need_review) / total * 100:.1f}%")
    lines.append(f"  clause 为 null 占比：{len(null_clause)}/{len(claims)} "
                 f"= {len(null_clause) / total * 100:.1f}%")
    if need_review:
        lines.append(f"  需复核条目：{', '.join(c.get('id') for c in need_review)}")
    if null_clause:
        lines.append(f"  clause 为 null 条目："
                     f"{', '.join(c.get('id') for c in null_clause)}")
    lines.append("")

    # 5. 回归检查：result 为“成立”的条目，其条文必须在库中且为 verified。
    failures = []
    for claim in claims:
        if claim.get("result") != "成立":
            continue
        if not claim.get("clause"):
            failures.append(f"{claim.get('id')}：成立但无条文号，无法核验")
            continue
        hit, verified = lookup(exact, fallback,
                               claim.get("standard"), claim.get("clause"))
        if not hit:
            failures.append(f"{claim.get('id')}：条文 "
                            f"{claim.get('standard')} {claim.get('clause')} "
                            f"在 rules.jsonl 中未检索到")
        elif not verified:
            failures.append(f"{claim.get('id')}：条文 "
                            f"{claim.get('standard')} {claim.get('clause')} "
                            f"在 rules.jsonl 中未标记为 verified")
    lines.append("五、回归检查（result 为“成立”的条目，其条文必须为 verified）")
    if failures:
        lines.append(f"  失败：{len(failures)} 项")
        for failure in failures:
            lines.append(f"    - {failure}")
    else:
        lines.append("  通过：全部“成立”条目的条文均已 verified")
    lines.append("")

    report = "\n".join(lines)
    print(report)
    if args.output:
        Path(args.output).write_text(report + "\n", encoding="utf-8")
        print(f"输出已写入：{args.output}")

    if failures:
        print("回归检查失败，退出码 1", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
