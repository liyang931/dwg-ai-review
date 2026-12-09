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

仅允许完整版本标识与条文标识精确匹配（NFKC、去空白）；不允许
去掉修订版、截断条文号或将表号与正文条号混同。verified 必须为
明确的规范库状态，且版本字段一致。重复记录按歧义处理。
条文库命中率仅表示索引一致性，不代表条文正确率或审图准确率。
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

VERIFIED_STRINGS = {"verified"}


def norm(text):
    """归一化：NFKC（全角转半角）后去掉全部空白字符。"""
    if text is None:
        return ""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text)))


def pick(obj, keys):
    """按别名顺序取第一个存在的字段值。"""
    for key in keys:
        if key in obj and obj[key] is not None:
            return obj[key]
    return None


def is_verified(status):
    """只接受明确的 verified 状态；禁止子串和布尔值隐式升级。"""
    return isinstance(status, str) and status.strip().lower() in VERIFIED_STRINGS


def has_explicit_version(standard):
    """最低限度版本标识检查；不代表现行有效性已经独立核实。"""
    return bool(re.fullmatch(r"(?:GB(?:/T)?|JGJ(?:/T)?)[0-9]+-[0-9]{4}(?:\([0-9]{4}年版\))?", norm(standard)))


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
    """完整标识索引。重复键保留为歧义，不能给出已验证结论。"""
    exact = {}
    for rule in rules:
        std = pick(rule, STANDARD_KEYS)
        clause = pick(rule, CLAUSE_KEYS)
        key = (norm(std), norm(clause))
        if not all(key):
            continue
        eligible = (
            is_verified(pick(rule, STATUS_KEYS))
            and has_explicit_version(std)
            and norm(rule.get("version")) == key[0]
        )
        exact.setdefault(key, []).append(eligible)
    return exact


def lookup(exact, standard, clause):
    """返回 (精确命中, 唯一且具备核实标记)；不回退至模糊匹配。"""
    entries = exact.get((norm(standard), norm(clause)), [])
    return bool(entries), len(entries) == 1 and entries[0] is True


def validate_confirmed_claims(claims, rules):
    """Bind every recorded required reference, not only the first citation.

    This tests identity and recorded verification status, never engineering
    applicability or correctness of the original evidence.
    """
    exact = build_rule_index(rules)
    by_id = {}
    for r in rules:
        by_id.setdefault(r.get("rule_id"), []).append(r)
    failures = []
    confirmed = [c for c in claims if c.get("result") == "成立"]
    if not confirmed:
        failures.append("无成立正例；禁止空集通过")
    for claim in confirmed:
        refs = claim.get("required_rule_refs")
        if not isinstance(refs, list) or not refs:
            failures.append(f"{claim.get('id')}：缺少完整 required_rule_refs")
            continue
        seen = set()
        for ref in refs:
            if not isinstance(ref, dict):
                failures.append(f"{claim.get('id')}：引用结构无效")
                continue
            rid = ref.get("rule_id")
            if not isinstance(rid, str) or not rid or rid in seen:
                failures.append(f"{claim.get('id')}：rule_id 缺失或重复")
                continue
            seen.add(rid)
            matches = by_id.get(rid, [])
            std, clause = ref.get("standard"), ref.get("clause")
            if (len(matches) != 1
                    or norm(matches[0].get("standard")) != norm(std)
                    or norm(matches[0].get("clause")) != norm(clause)
                    or not lookup(exact, std, clause)[1]):
                failures.append(f"{claim.get('id')}：{rid} 未通过完整引用门禁")
        if not any(isinstance(r, dict) and
                   norm(r.get("standard")) == norm(claim.get("standard")) and
                   norm(r.get("clause")) == norm(claim.get("clause")) for r in refs):
            failures.append(f"{claim.get('id')}：主引用未绑定")
    return failures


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
    exact = build_rule_index(rules)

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

    # 2. 完整标识命中率（仅统计 clause 非空的主张；不是准确率）
    with_clause = [c for c in claims if c.get("clause")]
    unmatched = []
    for claim in with_clause:
        hit, _ = lookup(exact,
                        claim.get("standard"), claim.get("clause"))
        if not hit:
            unmatched.append(claim)
    hit_count = len(with_clause) - len(unmatched)
    hit_rate = (hit_count / len(with_clause) * 100) if with_clause else 0.0
    lines.append("二、条文库精确命中率（不等于条文正确率）")
    lines.append(f"  待查条文：{len(with_clause)} 条，命中：{hit_count} 条，"
                 f"命中率：{hit_rate:.1f}%")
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
    failures = validate_confirmed_claims(claims, rules)
    lines.append("五、回归检查（result 为“成立”的条目，其条文必须为 verified）")
    if failures:
        lines.append(f"  失败：{len(failures)} 项")
        for failure in failures:
            lines.append(f"    - {failure}")
    else:
        lines.append("  通过：全部“成立”条目的引用通过库内身份门禁（不代表独立工程验证）")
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
