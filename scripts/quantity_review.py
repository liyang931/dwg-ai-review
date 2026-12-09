"""Measure explicitly selected model-space entities and compare scoped BoQ rows."""

import argparse
from collections import defaultdict
from decimal import Decimal
import csv
import json
import math
from pathlib import Path

import ezdxf
from shapely.geometry import Polygon

from convert_dwg import file_sha256
from dwg_common import geometry_input_reasons

UNITS = {"centerline": "m", "gross_outline": "m²", "insert_count": "个"}
UNIT_ALIASES = {"m": "m", "米": "m", "mm": "m", "毫米": "m",
                "m2": "m²", "m²": "m²", "㎡": "m²", "平方米": "m²",
                "mm2": "m²", "mm²": "m²", "个": "个", "台": "台", "套": "套", "樘": "樘", "只": "只"}
SCALES = {"mm": Decimal("0.001"), "毫米": Decimal("0.001"),
          "mm2": Decimal("0.000001"), "mm²": Decimal("0.000001")}
KINDS = {"duct", "pipe", "cable", "partition", "ceiling", "valve", "equipment"}


def measure(entity, basis):
    """Return a value in SI, an exact duplicate key and a human-locatable position."""
    kind = entity.dxftype()
    if basis == "insert_count":
        if kind != "INSERT" or entity.mcount != 1 or entity.dxf.name.startswith("*"):
            raise ValueError("unsupported_insert_or_array")
        point = tuple(entity.dxf.insert)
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


def review(drawing, profile, rows):
    result = {"status": "UNKNOWN", "compliance_status": "UNKNOWN",
              "drawing_sha256": file_sha256(drawing)}
    if result["drawing_sha256"] != profile.get("drawing_sha256"):
        return {**result, "reason": "profile_drawing_hash_mismatch"}
    groups = profile.get("groups")
    if not isinstance(groups, list) or not groups:
        raise ValueError("profile_requires_groups")
    by_id = {}
    handles = set()
    for group in groups:
        key = group["item_id"]
        chosen = group["handles"]
        if (not isinstance(key, str) or not key or key in by_id
                or group.get("basis") not in UNITS or group.get("kind") not in KINDS
                or not isinstance(group.get("scope"), str) or not group["scope"]
                or not isinstance(chosen, list) or not chosen
                or not all(isinstance(handle, str) and handle for handle in chosen)):
            raise ValueError("invalid_profile_group")
        chosen = [handle.upper() for handle in chosen]
        if len(set(chosen)) != len(chosen) or handles.intersection(chosen):
            raise ValueError("handle_selected_multiple_times")
        handles.update(chosen)
        by_id[key] = (group, chosen)

    doc = ezdxf.readfile(drawing)
    gates = geometry_input_reasons(doc)
    if file_sha256(drawing) != result["drawing_sha256"]:
        return {**result, "reason": "drawing_changed_during_read"}
    model = {entity.dxf.handle: entity for entity in doc.modelspace()
             if entity.dxf.handle in handles}
    measured = []
    for item_id, (group, chosen) in by_id.items():
        basis = group["basis"]
        unit = UNITS[basis]
        if basis == "insert_count":
            unit = group.get("count_unit", "个")
            if unit not in {"个", "台", "套", "樘", "只"}:
                raise ValueError("invalid_count_unit")
        evidence, rejected = [], []
        keys = defaultdict(set)
        for handle in chosen if not gates else []:
            try:
                entity = model[handle]
                value, geometry, point = measure(entity, basis)
                evidence.append({"handle": handle, "layout": "Model", "layer": entity.dxf.layer,
                                 "point_mm": point, "quantity": value})
                # A single polyline and multiple LINE entities can encode the
                # same run. Track shared exact segments for centerlines.
                for key in geometry if basis == "centerline" else (geometry,):
                    keys[key].add(handle)
            except KeyError:
                rejected.append({"handle": handle, "reason": "not_found_in_model_space"})
            except ValueError as exc:
                rejected.append({"handle": handle, "reason": str(exc)})
        duplicates = sorted({tuple(sorted(members)) for members in keys.values() if len(members) > 1})
        total = math.fsum(item["quantity"] for item in evidence) if evidence else None
        comparison = compare(group, rows.get(item_id, []), total, unit,
                             bool(evidence) and not rejected and not duplicates and not gates)
        measured.append({"item_id": item_id, "scope": group["scope"], "basis": basis,
                         "kind": group["kind"], "unit": unit, "selected_quantity": total,
                         "design_total": None, "site_actual_quantity": None,
                         "duplicate_groups": duplicates, "rejected": rejected,
                         "evidence": evidence, "comparison": comparison})
    return {**result, "status": "CANDIDATES_ONLY" if not gates else "UNKNOWN",
            "geometry_gate_reasons": gates, "groups": measured,
            "unmapped_boq_items": sorted(item for item in rows if item not in by_id)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("drawing", type=Path)
    parser.add_argument("profile", type=Path)
    parser.add_argument("--boq", type=Path)
    parser.add_argument("--summary", action="store_true", help="limit evidence previews; retain counts")
    args = parser.parse_args()
    try:
        profile = json.loads(args.profile.read_text(encoding="utf-8-sig"))
        result = review(args.drawing, profile, load_boq(args.boq) if args.boq else {})
    except (OSError, ezdxf.DXFError, TypeError, AttributeError, KeyError,
            ArithmeticError, ValueError) as exc:
        result = {"status": "UNKNOWN", "compliance_status": "UNKNOWN",
                  "reason": "drawing_profile_or_boq_rejected", "diagnostic": str(exc)}
    if args.summary:
        for group in result.get("groups", []):
            for key in ("evidence", "rejected", "duplicate_groups"):
                group[f"{key}_count"] = len(group[key])
                group[key] = group[key][:8]
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 2 if result["status"] == "UNKNOWN" else 0


if __name__ == "__main__":
    raise SystemExit(main())
