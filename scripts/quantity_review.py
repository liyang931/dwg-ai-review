"""Recognize and measure supported model-space representations and scoped BoQ rows."""

import argparse
from collections import defaultdict
from decimal import Decimal
from fractions import Fraction
import csv
import json
import math
from pathlib import Path

import ezdxf
from ezdxf import bbox
from shapely.geometry import Polygon, box
from ezdxf.xclip import XClip

from convert_dwg import file_sha256
from component_views import COUNT_ROLES, inspect_components
from dwg_common import geometry_input_reasons
from engineering_graph import classify, normalized, shape, symbol_bounds

UNITS = {"centerline": "m", "gross_outline": "m²", "insert_count": "个"}
UNIT_ALIASES = {"m": "m", "米": "m", "mm": "m", "毫米": "m",
                "m2": "m²", "m²": "m²", "㎡": "m²", "平方米": "m²",
                "mm2": "m²", "mm²": "m²", "个": "个", "台": "台", "套": "套", "樘": "樘", "只": "只"}
SCALES = {"mm": Decimal("0.001"), "毫米": Decimal("0.001"),
          "mm2": Decimal("0.000001"), "mm²": Decimal("0.000001")}
KINDS = {"duct", "pipe", "cable", "partition", "ceiling", "valve", "equipment",
         "steel_column", "opening", "fan_filter_unit", "sprinkler"}
BASIS_TYPES = {"centerline": {"LINE", "LWPOLYLINE"}, "gross_outline": {"LWPOLYLINE"},
               "insert_count": {"INSERT"}}


def measure(entity, basis):
    """Return a value in SI, an exact duplicate key and a human-locatable position."""
    kind = entity.dxftype()
    if basis == "insert_count":
        if kind != "INSERT" or entity.mcount != 1 or entity.dxf.name.startswith("*"):
            raise ValueError("unsupported_insert_or_array")
        if entity.block() is None or XClip(entity).has_clipping_path:
            raise ValueError("unresolved_or_clipped_insert")
        point = tuple(entity.ocs().to_wcs(entity.dxf.insert))
        if not all(math.isfinite(coordinate) for coordinate in point):
            raise ValueError("nonfinite_geometry")
        return 1, (entity.dxf.name.casefold(), point), point
    if kind == "LINE" and basis == "centerline":
        vertices = (tuple(entity.dxf.start), tuple(entity.dxf.end))
        value = math.dist(*vertices) / 1000
        key = (tuple(sorted(vertices)),)
    elif kind == "LWPOLYLINE":
        points = list(entity.get_points("xyb"))
        vertices = tuple(tuple(point) for point in entity.vertices_in_wcs())
        if (len(vertices) < 2 or any(point[2] for point in points)
                or not all(math.isfinite(c) for point in vertices for c in point)
                or any(point[2] != vertices[0][2] for point in vertices)):
            raise ValueError("unsupported_bulged_or_nonplanar_polyline")
        edges = list(zip(vertices, vertices[1:]))
        if entity.closed:
            edges.append((vertices[-1], vertices[0]))
        key = tuple(sorted(tuple(sorted(edge)) for edge in edges))
        if basis == "centerline":
            value = sum(math.dist(a, b) for a, b in edges) / 1000
        else:
            if not entity.closed or len(vertices) < 3:
                raise ValueError("outline_not_closed")
            polygon = Polygon([point[:2] for point in vertices])
            if not polygon.is_valid:
                raise ValueError("invalid_outline")
            value = polygon.area / 1_000_000
    else:
        raise ValueError("unsupported_geometry")
    if not math.isfinite(value) or value <= 0:
        raise ValueError("invalid_measurement")
    return value, key, vertices[0]


def load_boq(path):
    rows = defaultdict(list)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"item_id", "scope", "quantity_source", "basis", "unit", "quantity", "source_locator"}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ValueError("invalid_boq_columns")
        for row in reader:
            rows[row["item_id"]].append(row)
    return rows


def compare(group, rows, candidate, unit, complete):
    if not rows:
        return {"status": "UNKNOWN", "reason": "no_boq_row_for_item"}
    refs = [{"quantity_source": row["quantity_source"], "source_locator": row["source_locator"]}
            for row in rows]
    if len(rows) != 1:
        return {"status": "UNKNOWN", "reason": "multiple_rows_for_item", "row_refs": refs}
    row = rows[0]
    result = {"status": "UNKNOWN", "row_refs": refs}
    if row["quantity_source"] != "boq":
        return {**result, "reason": "quantity_source_is_not_boq"}
    if not row["source_locator"] or row["scope"] != group["scope"] or row["basis"] != group["basis"]:
        return {**result, "reason": "scope_basis_or_source_mismatch"}
    source_unit = (row["unit"] or "").strip().lower()
    if UNIT_ALIASES.get(source_unit) != unit:
        return {**result, "reason": "incompatible_unit", "boq_unit": row["unit"]}
    try:
        amount = Decimal(row["quantity"]) * SCALES.get(source_unit, 1)
        if not amount.is_finite() or amount < 0:
            raise ValueError
    except (ArithmeticError, TypeError, ValueError):
        return {**result, "reason": "invalid_boq_quantity"}
    result.update(boq_quantity=str(amount), unit=unit)
    if not complete:
        return {**result, "reason": "drawing_measurement_incomplete"}
    delta = Decimal(str(candidate)) - amount
    return {**result, "status": "CANDIDATE_COMPARISON", "drawing_minus_boq": str(delta)}


def discover_insert_groups(model):
    groups = {}
    for entity in model.query("INSERT"):
        name = normalized(entity.dxf.name)
        layer = normalized(entity.dxf.layer)
        role, _ = classify(entity)
        if role not in {"steel_column", "opening", "sprinkler", "fan_filter_unit", "valve"}:
            continue
        if entity.block() is None or not entity.dxf.handle:
            continue
        kind = role
        family = (kind, layer.casefold(), name.casefold())
        if family not in groups:
            groups[family] = {"item_id": "/".join(family), "kind": kind,
                              "scope": "all model-space representations",
                              "basis": "insert_count", "handles": [],
                              "count_unit": "台" if kind == "fan_filter_unit" else "个",
                              "recognizer": {"layer": layer, "block_name": name}}
        groups[family]["handles"].append(entity.dxf.handle)
    return [groups[key] for key in sorted(groups)]


def select_rule(model, group):
    selector = group.get("selector")
    if not isinstance(selector, dict) or set(selector) - {"layers", "block_names", "bounds_xy"}:
        raise ValueError("invalid_selection_rule")
    layers = selector.get("layers")
    blocks = selector.get("block_names")
    bounds = selector.get("bounds_xy")
    if (not isinstance(layers, list) or not layers or len(layers) > 100
            or not all(isinstance(value, str) and value.strip() for value in layers)
            or not isinstance(bounds, list) or len(bounds) != 4
            or not all(type(value) in (int, float) and math.isfinite(value) for value in bounds)
            or bounds[0] >= bounds[2] or bounds[1] >= bounds[3]):
        raise ValueError("rule_requires_exact_layers_and_model_space_bounds")
    if blocks is not None and (group["basis"] != "insert_count" or not isinstance(blocks, list)
            or not blocks or not all(isinstance(block, str) and block.strip() for block in blocks)):
        raise ValueError("invalid_exact_block_names")
    layers = {normalized(value).casefold() for value in layers}
    blocks = {normalized(value).casefold() for value in blocks} if blocks else set()
    cache = {}
    region = box(*bounds)
    handles = []
    unresolved = []
    for entity in model:
        kind = entity.dxftype()
        if kind not in BASIS_TYPES[group["basis"]] or normalized(entity.dxf.layer).casefold() not in layers:
            continue
        if blocks and normalized(entity.dxf.name).casefold() not in blocks:
            continue
        geometry = symbol_bounds(entity, cache) if kind == "INSERT" else shape(entity)
        if geometry is None:
            # Unsupported outline may enter the scope. Preserve uncertainty.
            unresolved.append({"handle": entity.dxf.handle, "reason": "selector_geometry_unresolved"})
        elif region.covers(geometry):
            handles.append(entity.dxf.handle)
        elif region.intersects(geometry):
            unresolved.append({"handle": entity.dxf.handle, "reason": "representation_crosses_scope_boundary"})
    return handles, unresolved


def overlapping_runs(segments):
    """Connected positive-length overlaps on exact 3D supporting lines.

    Keep occurrences, including backtracking inside a single polyline.
    Endpoints of each segment are lexicographically sorted by measure().
    """
    lines = defaultdict(list)
    for (a, b), handle in segments:
        if a == b:
            continue
        axis = next(i for i in range(3) if a[i] != b[i])
        start = tuple(map(Fraction, a))
        delta = [Fraction(v) - u for u, v in zip(start, b)]
        slope = tuple(d / delta[axis] for d in delta)
        intercept = tuple(u - m * start[axis] for u, m in zip(start, slope))
        lines[slope, intercept].append((a[axis], b[axis], handle))

    conflicts = set()
    for runs in lines.values():
        end, members = None, []
        for low, high, handle in sorted(runs):
            if end is None or low >= end:
                if len(members) > 1:
                    conflicts.add(tuple(sorted(set(members))))
                end, members = high, [handle]
            else:
                end = max(end, high)
                members.append(handle)
        if len(members) > 1:
            conflicts.add(tuple(sorted(set(members))))
    return conflicts


def view_measurements(doc, component_review, gates):
    """Keep candidate measurements within one bounded model-space plan."""
    grouped = defaultdict(list)
    views = {view["view_id"]: view for view in component_review.get("views", [])}
    related = defaultdict(list)
    for link in component_review.get("cross_view_links", []):
        plan = next(row for row in link["evidence"] if row["view_kind"] == "plan")
        related[plan["representation"]["handle"]].extend(
            row["representation"]["handle"] for row in link["evidence"] if row["view_kind"] != "plan")
    for row in component_review.get("observations", []):
        basis = "insert_count" if row["kind"] in COUNT_ROLES else row.get("measurement_basis")
        if row["view_kind"] == "plan" and basis:
            grouped[(row["view_id"], row["kind"], basis)].append(row)
    results = []
    for (view_id, kind, basis), rows in sorted(grouped.items()):
        evidence, rejected, possible_duplicates = [], [], defaultdict(set)
        segments = []
        attribute_ids = defaultdict(set)
        for row in rows if not gates else []:
            handle = row["representation"]["handle"]
            try:
                entity = doc.entitydb[handle]
                value, keys, point = measure(entity, basis)
                if basis == "insert_count":
                    # Count only symbols whose geometry is wholly inside the
                    # candidate view, including transformed block geometry.
                    extent = bbox.extents([entity])
                    if (not extent.has_data
                            or not all(math.isfinite(n) for p in (extent.extmin, extent.extmax) for n in p)
                            or not box(*views[view_id]["bounds_xy"]).covers(box(
                                extent.extmin.x, extent.extmin.y, extent.extmax.x, extent.extmax.y))):
                        raise ValueError("insert_extent_unresolved_or_outside_view")
                evidence.append({**row, "quantity": value, "point_mm": point,
                                 "other_view_reference_candidates": related[handle]})
                # Identical insert coordinates using renamed blocks are still unresolved.
                if basis == "insert_count":
                    # Keep both checks: remote base points can also mask coincident graphics.
                    possible_duplicates[("symbol", *row["symbol_bounds_xy"])].add(handle)
                    keys = point
                for key in keys if basis == "centerline" else (keys,):
                    if basis == 'centerline':
                        segments.append((key, handle))
                    else:
                        possible_duplicates[key].add(handle)
                if row.get("instance_tag"):
                    attribute_ids[row["instance_tag"]].add(handle)
            except (KeyError, ValueError) as exc:
                rejected.append({"handle": handle, "reason": str(exc)})
        duplicates = sorted({tuple(sorted(handles))
                             for handles in (*possible_duplicates.values(), *attribute_ids.values())
                             if len(handles) > 1} | overlapping_runs(segments))
        total = (math.fsum(row["quantity"] for row in evidence)
                 if evidence and not rejected and not duplicates else None)
        unit = "台" if kind == "fan_filter_unit" else UNITS[basis]
        results.append({"view": views[view_id], "kind": kind, "basis": basis, "unit": unit,
                        "representation_candidate_count": len(rows),
                        "selected_view_quantity": total, "design_total": None,
                        "site_actual_quantity": None, "duplicate_groups": duplicates,
                        "comparison": {"status": "UNKNOWN", "reason": "automatic_scope_not_verified"},
                        "evidence": evidence, "rejected": rejected})
    return results


def review(drawing, profile, rows):
    result = {"status": "UNKNOWN", "compliance_status": "UNKNOWN",
              "drawing_sha256": file_sha256(drawing)}
    if profile is not None and result["drawing_sha256"] != profile.get("drawing_sha256"):
        return {**result, "reason": "profile_drawing_hash_mismatch"}
    automatic = profile is None
    doc = ezdxf.readfile(drawing)
    if file_sha256(drawing) != result["drawing_sha256"]:
        return {**result, "reason": "drawing_changed_during_read"}
    model_space = doc.modelspace()
    gates = geometry_input_reasons(doc)
    if automatic:
        component_review = inspect_components(doc, include_details=True)
        result["view_measurements"] = view_measurements(doc, component_review, gates)
        result["component_scope"] = {
            key: value for key, value in component_review.items()
            if key not in {"observations", "views", "cross_view_links"}}
    groups = discover_insert_groups(model_space) if automatic else profile.get("groups")
    if automatic and not groups:
        state = "CANDIDATES_ONLY" if result["view_measurements"] and not gates else "UNKNOWN"
        return {**result, "status": state, "geometry_gate_reasons": gates,
                "reason": "no_legacy_insert_groups" if result["view_measurements"]
                          else "no_supported_component_candidates", "groups": []}
    if not isinstance(groups, list) or not groups:
        raise ValueError("profile_requires_groups")
    by_id = {}
    handles = set()
    for group in groups:
        key = group["item_id"]
        if (not isinstance(key, str) or not key or key in by_id
                or group.get("basis") not in UNITS or group.get("kind") not in KINDS
                or not isinstance(group.get("scope"), str) or not group["scope"]
                or ("handles" in group) == ("selector" in group)):
            raise ValueError("invalid_profile_group")
        rule_selected = "selector" in group
        chosen, unresolved = (select_rule(model_space, group) if rule_selected
                              else (group["handles"], []))
        if (not isinstance(chosen, list) or (not chosen and not rule_selected)
                or not all(isinstance(handle, str) and handle for handle in chosen)):
            raise ValueError("invalid_profile_group")
        chosen = [handle.upper() for handle in chosen]
        if len(set(chosen)) != len(chosen) or handles.intersection(chosen):
            raise ValueError("handle_selected_multiple_times")
        handles.update(chosen)
        by_id[key] = (group, chosen, unresolved, rule_selected)

    model = {entity.dxf.handle: entity for entity in model_space
             if entity.dxf.handle in handles}
    measured = []
    for item_id, (group, chosen, unresolved, rule_selected) in by_id.items():
        basis = group["basis"]
        unit = UNITS[basis]
        if basis == "insert_count":
            unit = group.get("count_unit", "个")
            if unit not in {"个", "台", "套", "樘", "只"}:
                raise ValueError("invalid_count_unit")
        evidence, rejected = [], list(unresolved)
        segments = []
        keys = defaultdict(set)
        for handle in chosen if not gates else []:
            try:
                entity = model[handle]
                value, geometry, point = measure(entity, basis)
                evidence.append({"handle": handle, "layout": "Model", "layer": entity.dxf.layer,
                                 "point_mm": point, "quantity": value})
                if basis == "centerline":
                    segments.extend((edge, handle) for edge in geometry)
                else:
                    keys[geometry].add(handle)
            except KeyError:
                rejected.append({"handle": handle, "reason": "not_found_in_model_space"})
            except ValueError as exc:
                rejected.append({"handle": handle, "reason": str(exc)})
        duplicates = sorted(overlapping_runs(segments) | {
            tuple(sorted(members)) for members in keys.values() if len(members) > 1})
        total = math.fsum(item["quantity"] for item in evidence) if evidence and not duplicates else None
        comparison = ({"status": "UNKNOWN", "reason": "automatic_scope_not_verified"}
                      if automatic else compare(group, rows.get(item_id, []), total, unit,
                          bool(evidence) and not rejected and not duplicates and not gates))
        measured.append({"item_id": item_id, "scope": group["scope"], "basis": basis,
                         "kind": group["kind"], "unit": unit, "selected_quantity": total,
                         "selection_method": ("catalog" if automatic else
                                              "scoped_rule" if rule_selected else "explicit_handles"),
                         "representation_candidate_count": len(chosen),
                         "recognizer": group.get("recognizer") or group.get("selector"),
                         "candidate_handles": chosen,
                         "design_total": None, "site_actual_quantity": None,
                         "duplicate_groups": duplicates, "rejected": rejected,
                         "evidence": evidence, "comparison": comparison})
    return {**result, "status": "CANDIDATES_ONLY" if not gates else "UNKNOWN",
            "geometry_gate_reasons": gates, "groups": measured,
            "unmapped_boq_items": sorted(item for item in rows if item not in by_id)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("drawing", type=Path)
    parser.add_argument("profile", type=Path, nargs="?")
    parser.add_argument("--boq", type=Path)
    parser.add_argument("--summary", action="store_true", help="limit evidence previews; retain counts")
    args = parser.parse_args()
    try:
        profile = json.loads(args.profile.read_text(encoding="utf-8-sig")) if args.profile else None
        result = review(args.drawing, profile, load_boq(args.boq) if args.boq else {})
    except (OSError, ezdxf.DXFError, TypeError, AttributeError, KeyError,
            ArithmeticError, ValueError) as exc:
        result = {"status": "UNKNOWN", "compliance_status": "UNKNOWN",
                  "reason": "drawing_profile_or_boq_rejected", "diagnostic": str(exc)}
    if args.summary:
        for collection in ("groups", "view_measurements"):
            entries = result.get(collection, [])
            result[f"{collection}_count"] = len(entries)
            result[collection] = entries[:30]
        for group in [*result["groups"], *result["view_measurements"]]:
            for key in ("evidence", "rejected", "duplicate_groups", "candidate_handles"):
                if key in group:
                    group[f"{key}_count"] = len(group[key])
                    group[key] = group[key][:8]
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 2 if result["status"] == "UNKNOWN" else 0


if __name__ == "__main__":
    raise SystemExit(main())
