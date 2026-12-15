#!/usr/bin/env python3
"""rules/retrieve.py -- 公开 distilled 规则库检索（最小可用版）。

检索对象：rules/rules.jsonl（条款号＋意译要点＋阈值，不含标准原文）。
本脚本只读公开层；私有层（核对稿原文要点＋合法取得的标准 PDF）不出本机，
不在本脚本检索范围内。

用法：
    python retrieve.py "表 3.7.4"              # 条文号精确查找
    python retrieve.py "GB 50016 表 3.7.4"     # 标准号＋条文号精确查找
    python retrieve.py --clause "§4.2.4"       # 仅精确查找
    python retrieve.py 预作用系统 误喷          # 关键词检索（BM25 打分）
    python retrieve.py 视频留存 --limit 3       # 关键词检索，取前 3 条
    python retrieve.py --json "疏散距离"        # 以 JSON 输出结果

规则：
- 明确标准号＋条号或条号查询：只精确查找；无精确结果不得转为关键词命中。其他关键词查询可走 BM25。
- 关键词检索为 BM25 风格打分（词频＋文档长度归一化），不含向量检索。
- 查不到返回“未找到，判待核实”，不编造条文号。
- status 为 pending 的规则会在输出中标注“待核实，不得作为引用依据”；
  pending 规则只作占位与待办提示，不得在审图结论中引用。

TODO:
- 向量检索：待私有层建成后，在本机接 BGE-M3 embedding＋Chroma/Qdrant，
  与本脚本的 BM25 做混合检索＋rerank；向量文件不出本机、不进公开仓库。
- 适用条件过滤：检索时先按厂房类别／洁净等级／火灾危险性类别过滤，
  再按语义召回（见 docs/rag-plan.md）。
- 验收：抽 20 条已核对过的条文查 top-5 命中率与条款号准确率。

仅用 Python 标准库，不新增依赖。
"""

import argparse
import json
import math
import os
import re
import sys
import unicodedata

DEFAULT_RULES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rules.jsonl")

# BM25 参数
K1 = 1.5
B = 0.75


def load_rules(path):
    """读 rules.jsonl，每行一个规则对象。"""
    rules = []
    with open(path, encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rules.append(json.loads(line))
            except json.JSONDecodeError as exc:
                print("规则文件第 %d 行解析失败：%s" % (lineno, exc), file=sys.stderr)
                sys.exit(2)
    return rules


def normalize(text):
    """归一化：去空白、全角转半角（数字与字母）、小写。"""
    if text is None:
        return ""
    text = re.sub(r"\s+", "", str(text))
    out = []
    for ch in text:
        code = ord(ch)
        if 0xFF01 <= code <= 0xFF5E:  # 全角 ASCII 区
            out.append(chr(code - 0xFEE0))
        elif code == 0x3000:  # 全角空格
            continue
        else:
            out.append(ch)
    return "".join(out).lower()


STANDARD_BASE = r"(?:gb|jgj|db\d{2}|cecs|t/cecs|cjj|jts|dl|sh|hg)(?:\s*/\s*t|t)?\s*\d+"
EDITION = r"(?:-\d{4}(?:\(\d{4}年版\))?)?"
STANDARD_TOKEN = re.compile(rf"(?<![a-z0-9]){STANDARD_BASE}{EDITION}(?![a-z0-9])")
CLAUSE_IDENTITY = re.compile(
    r"(表|§|第)?(\d+(?:\.\d+)+[a-z]?)(?:条)?(?:(?:第(\d+)款)|\((\d+)\))?"
)
RULE_ID = re.compile(r"(?<![a-z0-9])[a-z]+-\d+(?![a-z0-9-])")


def standard_tokens(text):
    normalized = unicodedata.normalize("NFKC", str(text or "")).lower()
    normalized = normalized.translate(str.maketrans("–—−", "---"))
    return [normalize(match.group()).replace("gbt", "gb/t")
            for match in STANDARD_TOKEN.finditer(normalized)]


def identity_parts(query):
    """Parse an identity without dropping the edition, table marker or subclause."""
    q = normalize(query).translate(str.maketrans("–—−", "---")).replace("gbt", "gb/t")
    match = re.fullmatch(rf"({STANDARD_BASE}{EDITION})?({CLAUSE_IDENTITY.pattern})", q)
    if not match:
        return None
    standard, _, kind, number, sub1, sub2 = match.groups()
    return standard or "", "table" if kind == "表" else "article", number, sub1 or sub2 or ""


def is_identity_query(query):
    q = unicodedata.normalize("NFKC", str(query or "")).lower()
    return (identity_parts(query) is not None or bool(standard_tokens(query))
            or bool(RULE_ID.search(q))
            or bool(re.search(r"(?:表|§|第)\s*\d+(?:\s*\.\s*\d+)+", q)))


def exact_lookup(rules, query):
    """条文号精确查找：支持 clause 本身，或 标准号＋clause 的组合。"""
    q = normalize(query).translate(str.maketrans("–—−", "---")).replace("gbt", "gb/t")
    requested = identity_parts(q)
    requested_standard = q if re.fullmatch(rf"{STANDARD_BASE}{EDITION}", q) else None
    hits = []
    for rule in rules:
        clause = normalize(rule.get("clause", ""))
        tokens = standard_tokens(rule.get("standard"))
        # A reference that names multiple standards cannot establish clause ownership.
        accepted = {tokens[0], tokens[0].split("-", 1)[0]} if len(tokens) == 1 else set()
        actual = identity_parts(clause)
        if (
            (q and q in {clause, normalize(rule.get("rule_id"))})
            or (requested_standard and requested_standard in accepted)
            or any(q == standard + clause for standard in accepted if clause)
            or (requested and actual and requested[1:] == actual[1:]
                and (not requested[0] or requested[0] in accepted))
        ):
            hits.append(rule)
    return hits


def tokenize(text):
    """分词：连续字母数字成词，单个汉字成词（中文检索的简易做法）。"""
    text = normalize(text)
    tokens = []
    buf = ""
    for ch in text:
        if "\u4e00" <= ch <= "\u9fff":
            if buf:
                tokens.append(buf)
                buf = ""
            tokens.append(ch)
        elif ch.isalnum():
            buf += ch
        else:
            if buf:
                tokens.append(buf)
                buf = ""
    if buf:
        tokens.append(buf)
    return tokens


def bm25_search(rules, query, limit=5):
    """BM25 风格关键词检索，返回 [(score, rule), ...]（score > 0）。"""
    qterms = tokenize(query)
    if not qterms:
        return []
    docs = []
    for rule in rules:
        text = " ".join(
            str(rule.get(k) or "")
            for k in ("rule_id", "standard", "clause", "note", "threshold", "applicability")
        )
        docs.append(tokenize(text))
    n = len(docs)
    avgdl = sum(len(d) for d in docs) / max(n, 1)
    df = {}
    for d in docs:
        for t in set(d):
            df[t] = df.get(t, 0) + 1
    scored = []
    # 单字分词下常见字易误命中：要求命中去重查询词不少于一半，否则判未找到。
    min_matched = max(1, math.ceil(len(set(qterms)) * 0.5))
    for rule, doc in zip(rules, docs):
        tf = {}
        for t in doc:
            tf[t] = tf.get(t, 0) + 1
        matched = [t for t in set(qterms) if t in tf]
        if len(matched) < min_matched:
            continue
        score = 0.0
        dl = len(doc)
        for t in matched:
            if t not in tf:
                continue
            idf = math.log(1 + (n - df.get(t, 0) + 0.5) / (df.get(t, 0) + 0.5))
            denom = tf[t] + K1 * (1 - B + B * dl / avgdl) if avgdl else tf[t] + K1
            score += idf * (tf[t] * (K1 + 1)) / denom
        if score > 0:
            scored.append((score, rule))
    scored.sort(key=lambda x: -x[0])
    return scored[:limit]


def format_rule(rule, score=None):
    """一条规则的展示：rule_id、standard、clause、version、意译要点、阈值、status。"""
    lines = [
        "rule_id：" + str(rule.get("rule_id")),
        "standard：" + str(rule.get("standard")),
        "clause：" + str(rule.get("clause")),
        "version：" + str(rule.get("version")),
        "status：" + str(rule.get("status")),
        "意译要点：" + str(rule.get("note")),
        "阈值：" + (str(rule.get("threshold")) if rule.get("threshold") else "—"),
    ]
    if rule.get("applicability"):
        lines.append("适用条件：" + str(rule.get("applicability")))
    if score is not None:
        lines.append("BM25 得分：%.3f" % score)
    if rule.get("status") == "pending":
        lines.append("【待核实：该条未取到原文或承接条款未定位，不得作为引用依据】")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="检索公开 distilled 规则库 rules/rules.jsonl（条款号＋意译要点，不含标准原文）。",
        epilog="示例：python retrieve.py \"表 3.7.4\"；python retrieve.py \"GB 50016 表 3.7.4\"；"
        "python retrieve.py 预作用系统 误喷；python retrieve.py 视频留存 --limit 3",
    )
    parser.add_argument("query", nargs="*", help="检索词：条文号（如 表 3.7.4）或关键词")
    parser.add_argument("--clause", metavar="CLAUSE", help="仅做条文号精确查找，如 --clause \"§4.2.4\"")
    parser.add_argument("--rules", default=DEFAULT_RULES, help="规则库路径（默认 rules/rules.jsonl）")
    parser.add_argument("--limit", type=int, default=5, help="关键词检索返回条数（默认 5）")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    args = parser.parse_args(argv)

    query = args.clause or " ".join(args.query).strip()
    if not query:
        parser.print_help()
        return 2

    rules = load_rules(args.rules)

    hits = exact_lookup(rules, query)
    mode = "精确命中"
    scored = None
    exact_only = bool(args.clause) or is_identity_query(query)
    if not hits and not exact_only:
        scored = bm25_search(rules, query, limit=args.limit)
        hits = [rule for _, rule in scored]
        mode = "关键词命中"

    if not hits:
        if args.json:
            print(json.dumps({"status":"NO_EXACT_MATCH" if exact_only else "NO_CANDIDATES",
                              "candidates":[]}, ensure_ascii=False))
        else:
            print("无精确结果，判待核实" if exact_only else "未找到，判待核实")
        return 1

    if args.json:
        out = []
        for i, r in enumerate(hits):
            out.append(
                {
                    "rule_id": r.get("rule_id"),
                    "standard": r.get("standard"),
                    "clause": r.get("clause"),
                    "version": r.get("version"),
                    "note": r.get("note"),
                    "threshold": r.get("threshold"),
                    "status": r.get("status"),
                    "score": (scored[i][0] if scored else None),
                }
            )
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    print("%s：%d 条（查询：%s）\n" % (mode, len(hits), query))
    for i, rule in enumerate(hits):
        score = scored[i][0] if scored else None
        print(format_rule(rule, score))
        print("-" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
