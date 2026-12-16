"""Owner drawing/BOQ evidence review, shared by CLI and read-only stdio MCP."""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from owner_sources import (BASES, CASE_LIMIT, MAX_FINDINGS, SUPPLY, InputError, checked, digest,
                           json_exact, key, local_bytes, norm, read_cad, read_xlsx, sha)

VERSION = "v0.4.7-lab"
TRACKS = {"auto", "drawing", "boq", "both"}
DISCLAIMER = "范围内证据核对；不裁决法定合规、不生成清单、不组价、不计算结算量。"


def serial(value):
    return format(value, "f")


def checked_scope(scope):
    return key(scope)


def entries(data, name, cap):
    rows = data.get(name)
    checked(isinstance(rows, list) and 0 < len(rows) <= cap and
            all(isinstance(r, dict) for r in rows), f"invalid_{name}_list")
    return rows


def _drawings(data):
    result = []
    names = set()
    hashes = set()
    for item in entries(data, "drawings", 12):
        desc = {name: norm(item.get(name)) for name in (
            "file", "drawing", "revision", "issue", "floor", "axes", "layout", "layer")}
        desc["scope"] = checked_scope(item.get("scope"))
        desc["sha256"] = digest(item.get("sha256"))
        desc["role"] = item.get("role")
        checked(desc["role"] in ("parameters", "quantity", "both"), "drawing_role_unrecognized")
        checked(desc["file"] == item["file"], "drawing_file_name_must_be_exact")
        checked(desc["file"].casefold() not in names and desc["sha256"] not in hashes,
                "same_drawing_reused_in_package")
        names.add(desc["file"].casefold())
        hashes.add(desc["sha256"])
        if item.get("equipment_block") is not None:
            desc["equipment_block"] = norm(item["equipment_block"])
        result.append(desc)
    return result


def _book(data):
    cfg = data.get("boq")
    checked(isinstance(cfg, dict), "boq_not_supplied")
    file = norm(cfg.get("file"))
    checked(file == cfg["file"], "boq_file_name_must_be_exact")
    sheets = cfg.get("sheets")
    checked(isinstance(sheets, list) and 0 < len(sheets) <= 8 and
            all(isinstance(s, str) and s and s == norm(s) for s in sheets) and
            len(set(sheets)) == len(sheets), "boq_sheet_scope_invalid")
    n = cfg.get("header_row", 1)
    checked(type(n) is int and 1 <= n <= 15, "boq_header_row_invalid")
    complete = cfg.get("complete_scopes", [])
    checked(isinstance(complete, list) and len(complete) <= 12, "boq_complete_scopes_invalid")
    complete = {checked_scope(s) for s in complete}
    return {"file": file, "sha256": digest(cfg.get("sha256")), "issue": norm(cfg.get("issue")),
            "sheets": sheets, "header_row": n, "complete_scopes": complete}


def _rules(data):
    rules = data.get("scope_rules", [])
    checked(isinstance(rules, list) and len(rules) <= 100 and
            all(isinstance(r, dict) for r in rules), "scope_rules_invalid")
    result = {}
    for r in rules:
        k = (checked_scope(r.get("scope")), key(r.get("object")))
        checked(k not in result, "multiple_scope_rules_for_object")
        supply = SUPPLY.get(norm(r.get("supply")))
        basis = BASES.get(norm(r.get("basis")))
        checked(supply and basis and type(r.get("separate_line")) is bool, "scope_rule_values_invalid")
        rule = {"supply": supply, "basis": basis, "separate_line": r["separate_line"],
                "locator": norm(r.get("locator"))}
        if r.get("feature") is not None:
            feature = norm(r["feature"])
            checked(re.fullmatch(r"规格=[A-Za-z0-9_.+/-]{1,50}", feature), "feature_template_unsupported")
            rule["feature"] = feature
        result[k] = rule
    return result


def _state(findings):
    stats = Counter(r["status"] for r in findings)
    return {"status": ("HAS_CONFIRMED_DIFFERENCE" if stats["CONFIRMED"] else
                       "HAS_PENDING" if stats["PENDING"] else
                       "NO_DIFFERENCE_IN_CHECKED_SCOPE" if stats["MATCHED"] else "NOT_RUN"),
            "counts": {n: stats[n] for n in ("CONFIRMED", "PENDING", "MATCHED")},
            "truncated": max(0, len(findings) - MAX_FINDINGS),
            "findings": sorted(findings, key=lambda r: {"CONFIRMED": 0, "PENDING": 1, "MATCHED": 2}[r["status"]])[:MAX_FINDINGS]}


def _row(status, kind, scope=None, object_id=None, evidence=(), **details):
    return {"status": status, "kind": kind, "scope": scope, "object": object_id,
            "evidence": list(evidence), **details}


def _scope_metadata(sources):
    grouped = defaultdict(set)
    for d in sources:
        grouped[d["scope"]].add((d["floor"], d["axes"]))
    return {scope for scope, vals in grouped.items() if len(vals) != 1}


def _sources(root, descriptions, issue, bad_scopes, role):
    answer = []
    for desc in descriptions:
        if desc["role"] not in {role, "both"}:
            continue
        if desc["issue"] != issue or desc["scope"] in bad_scopes:
            answer.append((desc, {"facts": [], "issues": [
                "drawing_issue_not_same" if desc["issue"] != issue else "scope_floor_axes_inconsistent"]}))
            continue
        answer.append((desc, read_cad(desc, root, scan_parameters=role == "parameters",
                                     scan_quantities=role == "quantity")))
    return answer


def _parameter_review(root, descriptions, issue, bad_scopes, trusted):
    result, groups = [], defaultdict(list)
    sources = _sources(root, descriptions, issue, bad_scopes, "parameters")
    if not sources:
        return _state([_row("PENDING", "NO_REGISTERED_PARAMETER_DRAWINGS")])
    contaminated = {d["scope"] for d, read in sources if read["issues"]}
    for d, read in sources:
        if read["issues"]:
            result.append(_row("PENDING", "DRAWING_PARAMETER_SOURCE_PENDING",
                               d["scope"], evidence=[d], reasons=read["issues"]))
        if not read["facts"] and not read["issues"]:
            result.append(_row("PENDING", "NO_SUPPORTED_PARAMETER_LABELS", d["scope"], evidence=[d]))
        for f in read["facts"]:
            groups[(f["scope"], f["key"], f["property"])].append((d, f))
    for (scope, k, field), pairs in sorted(groups.items()):
        refs = [e for _, f in pairs for e in f["evidence"]]
        sources_sha = {d["sha256"] for d, _ in pairs}
        reason = ("issuance_pin_not_independently_bound" if not trusted else
                  "registered_scope_has_unresolved_source" if scope in contaminated else
                  "one_matching_field_source_only" if len(sources_sha) < 2 else
                  "parameter_multiple_values_in_one_drawing" if len(sources_sha) != len(pairs) else
                  "parameter_unit_or_value_unresolved" if any("error" in f for _, f in pairs) else None)
        if reason:
            result.append(_row("PENDING", "PARAMETER_COMPARISON_PENDING", scope, k, refs,
                               field=field, reason=reason))
            continue
        vals = [serial(f["canonical"]) for _, f in pairs]
        equal = len({f["canonical"] for _, f in pairs}) == 1
        result.append(_row("MATCHED" if equal else "CONFIRMED",
                           "DRAWING_PARAMETER_EQUAL" if equal else "CROSS_DRAWING_PARAMETER_DIFFERENCE",
                           scope, k, refs, field=field,
                           canonical_values=vals, unit=pairs[0][1]["unit"]))
    return _state(result)


def _scope_mentions(k, rows, scope):
    """A mention blocks omission unless it is a narrowly worded pure exclusion.

    A pure exclusion is only evidence against coverage by that other row,
    never evidence that an independent line is required.
    """
    token = re.escape(k) + r"(?![A-Za-z0-9_.+/-])"
    ident = re.compile(r"(?<![A-Za-z0-9_.+/-])" + token)
    pure_exclusion = re.compile(
        r"(?:不包含|不含|未包含|未含|未计入)\s*" + token +
        r"(?:\s*(?:控制柜|设备|主机|机组|风机|门体|风阀|灯具|管道))?[。.]?")
    blocked, excluded = [], []
    for r in rows:
        if r["scope"] != scope:
            continue
        text = r["source"]["feature"].upper()
        if not ident.search(text):
            continue
        if pure_exclusion.fullmatch(text):
            excluded.append({**r["source"], "mention_disposition": "explicit_exclusion"})
        else:
            blocked.append({**r["source"], "mention_disposition": "coverage_not_proven"})
    return blocked, excluded


def _boq_review(root, data, descs, issue, bad_scopes, trusted):
    try:
        cfg = _book(data)
        rules = _rules(data)
    except InputError as exc:
        return _state([_row("PENDING", "BOQ_INTAKE_PENDING", reason=str(exc))])
    if cfg["issue"] != issue:
        return _state([_row("PENDING", "BOQ_ISSUE_NOT_SAME", evidence=[
            {"file": cfg["file"], "declared_issue": cfg["issue"], "expected_issue": issue,
             "sha256": cfg["sha256"]}], reason="do_not_compare_different_issuances")])
    book = read_xlsx(root, cfg)
    result, sourced, qty_by, rows_by = [], defaultdict(list), defaultdict(list), defaultdict(list)
    if book["issues"]:
        result.append(_row("PENDING", "BOQ_SOURCE_COVERAGE_PENDING", evidence=[
            {"file": cfg["file"], "sha256": book.get("sha256"), "sheets": cfg["sheets"]},
            *book["unread_rows"][:16]], reasons=book["issues"],
                           unparsed_rows=len(book["unread_rows"])))
    for d, read in _sources(root, descs, issue, bad_scopes, "quantity"):
        sourced[d["scope"]].append((d, read))
        if read["issues"]:
            result.append(_row("PENDING", "DRAWING_QUANTITY_SOURCE_PENDING", d["scope"],
                               evidence=[d], reasons=read["issues"]))
        if not read["facts"] and not read["issues"]:
            result.append(_row("PENDING", "NO_SUPPORTED_DRAWING_QUANTITY", d["scope"], evidence=[d]))
        for f in read["facts"]:
            qty_by[(f["scope"], f["key"])].append(f)
    for row in book["rows"]:
        rows_by[(row["scope"], row["key"])].append(row)
    for scope, object_id in sorted(set(qty_by) | set(rows_by)):
        marks, rows = qty_by[(scope, object_id)], rows_by[(scope, object_id)]
        drawings = [e for f in marks for e in f["evidence"]]
        excel = [r["source"] for r in rows]
        refs = drawings + excel
        rule = rules.get((scope, object_id))
        provenance = ({"scope_decision_locator": rule["locator"]} if rule else {})
        reason = ("issuance_pin_not_independently_bound" if not trusted else
                  "workbook_coverage_not_proven" if book["issues"] else
                  "scope_multiple_unregistered_or_unreadable_drawings"
                  if len(sourced[scope]) != 1 or sourced[scope][0][1]["issues"] else
                  "drawing_quantity_ambiguous" if len(marks) > 1 or any("error" in f for f in marks)
                  else None)
        if reason:
            result.append(_row("PENDING", "BOQ_COMPARISON_PENDING", scope, object_id, refs,
                               reason=reason, **provenance))
            continue
        if not marks:
            result.append(_row("PENDING", "BOQ_ROW_WITHOUT_DRAWING_MATCH", scope, object_id, refs,
                               reason="not_verified_extra", **provenance))
            continue
        f = marks[0]
        if not rows:
            included, excluded = _scope_mentions(object_id, book["rows"], scope)
            if included or not rule or rule["supply"] != "supply_install" or not rule["separate_line"] or \
                    rule["basis"] != f["basis"] or scope not in cfg["complete_scopes"] or \
                    f["canonical"] <= 0:
                result.append(_row("PENDING", "NO_DIRECT_BOQ_ROW_PENDING", scope, object_id,
                                   refs + included + excluded, reason="scope_inclusion_or_coverage_unproven",
                                   **provenance))
            else:
                missing_evidence = {"file": cfg["file"], "sha256": book["sha256"],
                                    "sheets": cfg["sheets"], "search_scope": scope,
                                    "searched_object": object_id,
                                    "method": "all_supported_rows_exact_scope_and_object"}
                result.append(_row("CONFIRMED", "REQUIRED_SEPARATE_BOQ_LINE_MISSING", scope, object_id,
                                   refs + excluded + [missing_evidence], **provenance))
            continue
        if len(rows) > 1:
            invariant = {(r["basis"], r["dimension"], r["canonical"], r["source"]["supply"],
                          r["source"]["feature"]) for r in rows}
            extra_fields = any(r["source"].get("unmodeled_cells") for r in rows)
            proven = bool(not extra_fields and len(invariant) == 1 and rule and rule["separate_line"] and
                          rule["basis"] == f["basis"] == rows[0]["basis"] and
                          rule["supply"] == "supply_install" == rows[0]["source"]["supply"] and
                          rows[0]["canonical"] == f["canonical"] and
                          rows[0]["dimension"] == f["dimension"] and
                          f["canonical"] > 0 and scope in cfg["complete_scopes"])
            result.append(_row("CONFIRMED" if proven else "PENDING",
                               "DUPLICATE_FULL_BOQ_LINE" if proven else "MULTIPLE_ROWS_OR_INCLUDED_WORK",
                               scope, object_id, refs, no_sum=True,
                               **({"reason": "additional_unreviewed_row_fields"} if extra_fields else {}),
                               **provenance))
            continue
        r = rows[0]
        if r["basis"] != f["basis"]:
            result.append(_row("PENDING", "MEASUREMENT_BASIS_NOT_SAME", scope, object_id, refs,
                               **provenance))
            continue
        if rule and rule["supply"] != r["source"]["supply"]:
            result.append(_row("CONFIRMED", "SUPPLY_INSTALL_SCOPE_DIFFERENCE", scope, object_id,
                               refs, approved_scope=rule["supply"], **provenance))
            continue  # A scope disagreement also prevents a quantity comparison.
        if r["source"]["supply"] != "supply_install":
            result.append(_row("PENDING", "INCLUDED_OR_PARTIAL_SCOPE_PENDING", scope, object_id,
                               refs, **provenance))
            continue
        if r["dimension"] == "lump_sum" or f["dimension"] == "lump_sum":
            result.append(_row("PENDING", "LUMP_SUM_NOT_DIRECTLY_COMPARABLE", scope, object_id, refs,
                               **provenance))
            continue
        if r["dimension"] != f["dimension"]:
            result.append(_row("CONFIRMED", "BOQ_UNIT_DIMENSION_DIFFERENCE", scope, object_id,
                               refs, drawing_unit=f["unit"], boq_unit=r["unit"], **provenance))
            continue  # Never produce a difference in dissimilar units.
        feature = r["source"]["feature"]
        if rule and rule.get("feature") and rule["feature"].upper() != feature.upper():
            known = bool(re.fullmatch(r"规格=[A-Za-z0-9_.+/-]{1,50}", feature))
            result.append(_row("CONFIRMED" if known else "PENDING",
                               "BOQ_FEATURE_SPEC_DIFFERENCE" if known else "BOQ_FEATURE_NOT_COMPARABLE",
                               scope, object_id, refs, approved_spec=rule["feature"], **provenance))
            continue  # A feature mismatch may reflect a different object; don't compute a delta.
        difference = f["canonical"] - r["canonical"]
        result.append(_row("CONFIRMED" if difference else "MATCHED",
                           "BOQ_QUANTITY_DIFFERENCE" if difference else "BOQ_QUANTITY_EQUAL",
                           scope, object_id, refs, drawing_quantity=serial(f["canonical"]),
                           boq_quantity=serial(r["canonical"]), delta_drawing_minus_boq=serial(difference),
                           canonical_unit=f["unit"], basis=f["basis"], **provenance))
    if not result:
        result.append(_row("PENDING", "NO_COMPARABLE_BOQ_SCOPE"))
    return _state(result)


def review(project_root, relative_case, *, track="auto", pin=None):
    selected = "drawing" if track == "auto" else track
    result = {"version": VERSION, "schema": "owner-review-result/1", "track": selected,
              "requested_track": track,
              "compliance_status": "UNKNOWN", "may_decide_compliance": False,
              "may_certify_quantity": False, "disclaimer": DISCLAIMER}
    empty = {"status": "NOT_RUN", "counts": {"CONFIRMED": 0, "PENDING": 0, "MATCHED": 0},
             "truncated": 0, "findings": []}
    result.update(drawing=dict(empty), boq=dict(empty))
    try:
        checked(track in TRACKS, "unsupported_review_track")
        root = Path(project_root)
        checked(root.is_absolute() and root.is_dir(), "project_root_not_configured")
        root = root.resolve(strict=True)
        file = local_bytes(root, relative_case, {".json"}, CASE_LIMIT)
        file_sha = sha(file)
        result["case_sha256"] = file_sha
        trusted = pin is not None and digest(pin) == file_sha
        if pin is not None and not trusted:
            raise InputError("case_pin_mismatch")
        data = json_exact(file)
        checked(isinstance(data, dict) and data.get("schema") == "owner-review-case/1",
                "invalid_case_schema")
        issue = norm(data.get("issue"))
        result.update(issued_snapshot=issue, independently_pinned=trusted)
        descs = _drawings(data)
        bad_scopes = _scope_metadata(descs)
        if track == "auto":
            selected = "both" if data.get("boq") is not None else "drawing"
            result.update(track=selected, route_reason=("boq_registered" if selected == "both"
                                                        else "no_boq_registered"))
        if selected in {"drawing", "both"}:
            result["drawing"] = _parameter_review(root, descs, issue, bad_scopes, trusted)
        if selected in {"boq", "both"}:
            result["boq"] = _boq_review(root, data, descs, issue, bad_scopes, trusted)
    except (InputError, OSError, TypeError, RecursionError) as exc:
        reason = str(exc) if isinstance(exc, InputError) else "invalid_or_unavailable_review_case"
        result["intake_error"] = reason
        for name in ("drawing", "boq"):
            if name == selected or selected == "both":
                result[name] = _state([_row("PENDING", "INTAKE_PENDING", reason=reason)])
    return result


def cli(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", help="Relative path to owner-review-case/1 inside the authorized root")
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--track", default="auto", choices=sorted(TRACKS))
    parser.add_argument("--pin", help="Independently retained issue/coverage fixture receipt; absent: only pending")
    parser.add_argument("--format", choices=("json", "evidence-html"), default="json",
                        help="Return JSON or an offline locator-only page to stdout (no source files written)")
    options = parser.parse_args(argv)
    result = review(options.project_root, options.case, track=options.track, pin=options.pin)
    if options.format == "evidence-html":
        from owner_evidence_page import EvidencePageError, render_evidence_page
        try:
            sys.stdout.buffer.write(render_evidence_page(result).encode("utf-8"))
        except EvidencePageError as exc:
            print("Evidence page not produced: " + str(exc), file=sys.stderr)
            return 2
    else:
        print(json.dumps(result, allow_nan=False, ensure_ascii=False, indent=2))
    return 2 if result.get("intake_error") else 0


if __name__ == "__main__":
    raise SystemExit(cli())
