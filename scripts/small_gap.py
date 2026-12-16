"""Supplement sub-600 mm gaps with independently pinned WCS labels.

This is a deliberately narrow association, not a door detector. Only mutual
singletons are admissible, even if a maximum matching could fill more slots.
"""
from hashlib import sha256
import math
from pathlib import Path

from review_snapshot import Gap, document, drawing, limited_bytes

LIMIT = 512
FORMAT = "small-gap-v1"


def read_register(args):
    from review_gate import _specific
    if not args.small_gap_register or not args.small_gap_pin:
        raise Gap("both_register_and_external_pin_required")
    if (args.gap_min, args.gap_max, args.angle_tol, args.offset_tol,
            args.insert_radius) != (600, 2000, 1, 50, 1500):
        raise Gap("registered_gap_search_requires_default_geometry_parameters")
    raw = limited_bytes(Path(args.small_gap_register))
    if sha256(raw).hexdigest() != args.small_gap_pin:
        raise Gap("register_pin_mismatch")
    ref = document(raw)
    if (set(ref) != {"format", "sheet", "revision", "source", "wall_layer",
                     "drawing_sha256", "items"}
            or ref["format"] != FORMAT or ref["wall_layer"] != args.wall_layer
            or not all(_specific(ref[k]) and len(ref[k]) <= 128
                       for k in ("sheet", "revision", "source", "wall_layer"))
            or not isinstance(ref["items"], list) or not 1 <= len(ref["items"]) <= LIMIT):
        raise Gap("invalid_register_or_scope")

    def number(v):
        return type(v) in (int, float) and math.isfinite(v)

    ids = set()
    for item in ref["items"]:
        if (not isinstance(item, dict)
                or set(item) != {"id", "kind", "center_mm", "axis_deg"}
                or not _specific(item["id"]) or len(item["id"]) > 96
                or item["id"].strip().casefold() in ids
                or item["kind"] not in ("door", "not_door", "pending")
                or not isinstance(item["center_mm"], list) or len(item["center_mm"]) != 2
                or not all(number(v) for v in item["center_mm"])
                or not number(item["axis_deg"]) or not 0 <= item["axis_deg"] < 180):
            raise Gap("invalid_or_duplicate_register_item")
        ids.add(item["id"].strip().casefold())
    data = limited_bytes(Path(args.dxf), 50 * 1024 * 1024)
    if sha256(data).hexdigest() != ref["drawing_sha256"]:
        raise Gap("drawing_hash_mismatch")
    return drawing(data), {**ref, "register_sha256": args.small_gap_pin}


def _evidence_gap(doc, observed):
    from count_scope import visible
    if observed["marker_count"]:
        return "multiple_nearby_markers"
    first, second = observed["source_segments"]
    for segment in (first, second):
        inherited = None
        for step in segment["insert_path"]:
            if step["block_name"].startswith("*"):
                return "anonymous_parent"
            insert = doc.entitydb.get(step["insert_handle"])
            if insert is None:
                return "parent_unavailable"
            visible(doc, insert, inherited)
            if insert.dxf.layer != "0":
                inherited = insert.dxf.layer
        leaf = doc.entitydb.get(segment["handle"])
        if leaf is None:
            return "wall_unavailable"
        visible(doc, leaf, inherited)
    a, b = first["endpoints_xy_mm"]
    dx, dy = b[0] - a[0], b[1] - a[1]
    # The legacy 50 mm search tolerance does not establish collinearity.
    for x, y in second["endpoints_xy_mm"]:
        offset = abs((x - a[0]) * dy - (y - a[1]) * dx) / math.hypot(dx, dy)
        if not math.isfinite(offset) or offset > 1e-6:
            return "not_collinear"
    return None


def reconcile(doc, observed, register):
    if len(observed) > LIMIT:
        raise Gap("small_gap_review_budget_exceeded")
    items = register["items"] if register else []
    result = {"status": "NOT_REQUESTED", "matched": [], "unresolved": [],
              "missing": [], "extra": []}
    if register:
        result.update({k: v for k, v in register.items() if k != "items"})
    counts = [0] * len(items)
    neighbors = []
    for row in observed:
        options = []
        for i, item in enumerate(items):
            angle = abs(row["axis_deg"] - item["axis_deg"])
            if (min(angle, 180 - angle) <= 0.1
                    and math.dist(row["midpoint"], item["center_mm"]) <= 1):
                counts[i] += 1
                options.append(i)
        neighbors.append(options)
    result["missing"] = [item["id"] for item, n in zip(items, counts) if n == 0]
    for index, (row, options) in enumerate(zip(observed, neighbors)):
        reason = None
        if not register:
            reason = "multiple_nearby_markers" if row["marker_count"] else "no_independent_label"
        elif not options:
            reason = "unregistered_gap"
            result["extra"].append(index)
        elif len(options) != 1 or counts[options[0]] != 1:
            reason = "ambiguous_association"
        elif items[options[0]]["kind"] == "pending":
            reason = "pending_label"
        else:
            try:
                reason = _evidence_gap(doc, row)
            except Gap as exc:
                reason = str(exc)
        if reason:
            result["unresolved"].append({**row, "gap_index": index, "reason": reason,
                                         "reference_ids": [items[i]["id"] for i in options]})
        else:
            item = items[options[0]]
            result["matched"].append({**row, "gap_index": index, "reference_id": item["id"],
                                      "kind": item["kind"]})
    if result["missing"] or result["unresolved"]:
        result["status"] = "REVIEW_REQUIRED"
    elif register:
        result["status"] = "REGISTER_MATCHED"
    return result
