"""Independent, deterministic acceptance of bounded cross-view candidates.

The caller supplies handles and (optionally) a count. No caller-supplied
decision, reference, DXF object or approval is used as ground truth.
"""
from collections import defaultdict
import re

from ezdxf.xclip import XClip

from check_input_gates import check_input_gates
from component_views import (COUNT_ROLES, ID_VALUE, INSTANCE_TAGS, MODEL_BUDGET,
                             REFERENCE_VIEWS, inspect_components)
from dwg_common import geometry_input_reasons
from count_scope import checked_footprint, visible
from engineering_graph import normalized
from quantity_review import view_measurements
from review_engine import nonblank
from review_snapshot import Gap, drawing, snapshot
from review_trust import canonical_hash

BINDINGS = {"drawing_id", "revision", "drawing_sha256", "rule", "plan_view", "kind"}
HANDLE = re.compile(r"[0-9A-F]{1,16}")
UNKNOWN_VALUES = {"?", "-", "unknown", "unverified", "pending", "n/a", "none", "tbd",
                  "tbc", "未核", "待核", "待核实", "未提供", "未知", "不详",
                  "未定", "待定", "待确认", "暂定", "尚未确认"}


def _specific(value):
    return nonblank(value) and normalized(value).casefold() not in UNKNOWN_VALUES


def preflight(raw, scope, hashes):
    if set(scope) != BINDINGS | {"goal", "tags", "source_status"}:
        raise Gap("scope_incomplete_or_unsupported")
    if scope["source_status"] != "native_checked":
        raise Gap("native_or_tianzheng_readability_unconfirmed")
    if scope["drawing_sha256"] != hashes["drawing.dxf"]:
        raise Gap("scope_drawing_hash_mismatch")
    if (not all(_specific(scope[k]) and len(scope[k]) <= 128 for k in BINDINGS)
            or scope["goal"] not in ("cross_view_identity", "cross_view_count")
            or scope["kind"] not in COUNT_ROLES or scope["rule"] != "explicit_tag_v1"
            or not HANDLE.fullmatch(scope["plan_view"])):
        raise Gap("unsupported_goal_or_scope")
    tags = scope["tags"]
    if (not isinstance(tags, list) or not 1 <= len(tags) <= 32
            or not all(nonblank(t) and t.isascii() and t == t.upper()
                       and ID_VALUE.fullmatch(t) for t in tags)
            or len(set(tags)) != len(tags)):
        raise Gap("invalid_or_duplicate_target_tags")
    doc = drawing(raw)
    if len(doc.modelspace()) > MODEL_BUDGET:
        raise Gap("component_analysis_budget_exceeded")
    # Keep the specific blocker even when OpaqueGuard also reports it.
    if any(e.dxftype().upper().startswith(("TCH", "TIANZHENG", "ACAD_PROXY"))
           for e in doc.entitydb.values()):
        raise Gap("unsupported_proprietary_entities")
    if geometry_input_reasons(doc):
        raise Gap("check_units_xrefs_proxies_or_empty_model")
    if check_input_gates(doc)["cyclic_block_reference"]:
        raise Gap("cyclic_block_reference")
    return doc


def _reference(scope, reference):
    if (set(reference) != BINDINGS | {"items", "locator"}
            or not _specific(reference["locator"]) or len(reference["locator"]) > 256):
        raise Gap("reference_incomplete")
    if any(scope[k] != reference[k] for k in BINDINGS):
        raise Gap("reference_version_or_scope_mismatch")
    items = reference["items"]
    if not isinstance(items, list) or len(items) != len(scope["tags"]):
        raise Gap("reference_coverage_mismatch")
    by_tag, used = {}, set()
    for row in items:
        if (not isinstance(row, dict) or set(row) != {"tag", "plan_handle", "other_handle"}
                or row["tag"] not in scope["tags"] or row["tag"] in by_tag):
            raise Gap("reference_coverage_mismatch")
        for name in ("plan_handle", "other_handle"):
            handle = row[name]
            if not nonblank(handle) or not HANDLE.fullmatch(handle) or handle in used:
                raise Gap("invalid_or_reused_reference_handle")
            used.add(handle)
        by_tag[row["tag"]] = row
    return [by_tag[tag] for tag in scope["tags"]]


def _actual_tags(doc, scope, expected):
    # Check even unplaced or unsupported inserts skipped by the recognizer.
    # Visit each reachable definition once. A nested match already makes the
    # target ambiguous, so do not expand arbitrary instance trees.
    registered = {item[k] for item in expected for k in ("plan_handle", "other_handle")}
    matches = defaultdict(list)
    stack = [(entity, False) for entity in doc.modelspace().query("INSERT")]
    seen = set()
    while stack:
        entity, nested = stack.pop()
        name = entity.dxf.name.casefold()
        if name not in seen and entity.block() is not None:
            seen.add(name)
            stack.extend((child, True) for child in entity.block().query("INSERT"))
        fields = [a for a in entity.attribs if normalized(a.dxf.tag).casefold() in INSTANCE_TAGS]
        # Identity is global for the registered tags only. Untagged siblings
        # affect a count only where they can intersect a relevant plan.
        relevant = entity.dxf.handle in registered
        for field in fields:
            tag = normalized(field.dxf.text).upper()
            if tag in scope["tags"]:
                relevant = True
                visible(doc, field, entity.dxf.layer)
                if len(fields) != 1:
                    raise Gap("conflicting_instance_attributes")
                matches[tag].append(entity.dxf.handle)
        if relevant:
            visible(doc, entity)
            if (nested or entity.dxf.row_count != 1 or entity.dxf.column_count != 1
                    or entity.block() is None or XClip(entity).has_clipping_path):
                raise Gap("unsupported_nested_array_or_clipped_symbol")
    return matches


def _verify_location(doc, views, row):
    checked_footprint(doc, views, row)
    return {**row, "view": views[row["view_id"]]}


def accept(root, pin, proposal):
    """Reopen the pinned sources and reconstruct every registered pair."""
    raw, scope, reference, hashes = snapshot(root, pin)
    doc = preflight(raw, scope, hashes)
    expected = _reference(scope, reference)
    graph = inspect_components(doc, include_details=True)
    rows = {row["representation"]["handle"]: row for row in graph["observations"]}
    views = {v["view_id"]: v for v in graph["views"]}
    actual = _actual_tags(doc, scope, expected)
    evidence = []
    for item in expected:
        tag = item["tag"]
        handles = [item["plan_handle"], item["other_handle"]]
        if sorted(actual[tag]) != sorted(handles):
            raise Gap("tag_missing_ambiguous_or_reference_disagrees")
        plan, other = (rows.get(h) for h in handles)
        if (not plan or not other or plan["view_kind"] != "plan"
                or plan["view_id"] != scope["plan_view"]
                or other["view_kind"] not in REFERENCE_VIEWS
                or any(r.get("instance_tag") != tag or r["kind"] != scope["kind"]
                       or not r.get("instance_tag_handle") for r in (plan, other))):
            raise Gap("view_or_identity_unconfirmed")
        evidence.append({"tag": tag, "plan": _verify_location(doc, views, plan),
                         "other": _verify_location(doc, views, other)})

    calculated = {"items": expected}
    if scope["goal"] == "cross_view_count":
        groups = [g for g in view_measurements(doc, graph, [])
                  if g["view"]["view_id"] == scope["plan_view"] and g["kind"] == scope["kind"]]
        if len(groups) != 1 or groups[0]["selected_view_quantity"] != len(expected):
            raise Gap("plan_measurement_incomplete_or_ambiguous")
        group = groups[0]
        measured = {r["representation"]["handle"] for r in group["evidence"]}
        if measured != {item["plan_handle"] for item in expected}:
            raise Gap("plan_membership_mismatch")
        calculated.update(quantity=group["selected_view_quantity"], unit=group["unit"])
    if canonical_hash(proposal) != canonical_hash(calculated):
        raise Gap("proposal_disagrees_with_recalculation")
    return {**calculated, "reference_locator": reference["locator"], "evidence": evidence,
            "design_total": None, "site_actual_quantity": None}
