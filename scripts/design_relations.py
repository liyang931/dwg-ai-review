"""Structural review of a declared drawing package, not automatic CAD semantics.

All IDs, snapshot membership, property bases and evidence locators are supplied
by an external extraction/review workflow. Never infer identity by similar names.
No normative clause is asserted by these internal-consistency predicates.
"""
import argparse
import json
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from math import isfinite
from pathlib import Path
import sys

MAX_RECORDS = 500
MAX_TEXT = 512
DISCIPLINES = {"architecture", "structure", "hvac", "plumbing", "electrical", "fire"}


def text(value):
    return isinstance(value, str) and 0 < len(value.strip()) <= MAX_TEXT and value == value.strip()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def records(package, name):
    rows = package.get(name)
    require(isinstance(rows, list) and len(rows) <= MAX_RECORDS,
            "invalid or oversized " + name)
    require(all(isinstance(row, dict) for row in rows), "invalid " + name + " row")
    return rows


def fields(row, keys):
    require(all(text(row.get(k)) for k in keys), "missing or invalid " + "/".join(keys))


def value_of(row):
    value = row.get("value")
    if row.get("value_type") == "text":
        require(text(value), "invalid text observation")
        return value
    require(row.get("value_type") == "decimal" and text(value), "invalid decimal observation")
    try:
        value = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("invalid decimal observation") from exc
    require(value.is_finite(), "non-finite observation")
    return value


def review_coordination(package, drawings, emit):
    """Screen declared, registered 3D envelopes using a shared mm datum."""
    if "coordination_pairs" not in package:
        return 0
    pairs = records(package, "coordination_pairs")
    for pair in pairs:
        fields(pair, ("pair_id",))
        sides = pair.get("envelopes")
        require(isinstance(sides, list) and len(sides) == 2
                and all(isinstance(row, dict) for row in sides), "expected two envelopes")
        for row in sides:
            fields(row, ("drawing_id", "object_id", "discipline", "locator"))
            require(row["drawing_id"] in drawings and row["discipline"] in DISCIPLINES,
                    "unknown drawing or discipline")
        a, b = sides
        require(a["drawing_id"] != b["drawing_id"] and a["discipline"] != b["discipline"],
                "expected distinct drawings and disciplines")
        bounds = [row.get("bounds_xyz_mm") for row in sides]
        missing_basis = (
            any(not text(row.get(key)) for row in sides
                for key in ("registration_id", "registration_locator", "vertical_datum"))
            or a.get("registration_id") != b.get("registration_id")
            or a.get("vertical_datum") != b.get("vertical_datum")
            or any(row.get("basis") != "occupied_envelope" for row in sides))
        if missing_basis or any(value is None for value in bounds):
            emit("coordination_geometry_unresolved", "UNKNOWN", sides, pair_id=pair["pair_id"])
            continue
        for value in bounds:
            require(isinstance(value, list) and len(value) == 6
                    and all(type(n) in (int, float) and -1e12 <= n <= 1e12 and isfinite(n) for n in value)
                    and all(value[i] < value[i + 3] for i in range(3)),
                    "invalid bounds_xyz_mm")
        ab, bb = bounds
        overlap = [min(ab[i+3], bb[i+3]) - max(ab[i], bb[i]) for i in range(3)]
        if all(n > 0 for n in overlap):
            emit("cross_discipline_envelope_overlap", "FLAG", sides, pair_id=pair["pair_id"],
                 overlap_xyz_mm=overlap, requires_geometry_and_intent_review=True)
    return len(pairs)


def review_package(package):
    require(isinstance(package, dict), "expected package object")
    fields(package, ("snapshot_id",))
    require(type(package.get("inventory_complete")) is bool, "inventory completeness must be explicit")
    complete = package["inventory_complete"]
    drawings = {}
    findings = []
    checks = 0

    def emit(kind, status, evidence, **kwargs):
        findings.append({"kind": kind, "screening_status": status,
                         "compliance_status": "UNKNOWN", "evidence": evidence, **kwargs})

    for row in records(package, "drawings"):
        fields(row, ("drawing_id", "revision", "locator"))
        require(row["drawing_id"] not in drawings, "duplicate drawing identity in snapshot")
        require(type(row.get("detail_inventory_complete")) is bool,
                "detail inventory completeness must be explicit")
        details = row.get("details")
        require(isinstance(details, list) and len(details) <= MAX_RECORDS
                and all(text(d) for d in details) and len(set(details)) == len(details),
                "invalid detail inventory")
        drawings[row["drawing_id"]] = row

    requirements = records(package, "required_drawings")
    references = records(package, "references")
    observations = records(package, "observations")
    groups = defaultdict(list)
    required_ids = set()
    for row in requirements:
        fields(row, ("drawing_id", "requirement_locator"))
        key = row["drawing_id"]
        require(key not in required_ids, "duplicate required drawing")
        required_ids.add(key)
        checks += 1
        if key not in drawings:
            emit("required_drawing_not_found", "FLAG" if complete else "UNKNOWN",
                 [row], target=key, scope_complete=complete)

    for row in references:
        fields(row, ("source_drawing", "target_drawing", "locator"))
        require(row["source_drawing"] in drawings, "reference source not in snapshot")
        target = row["target_drawing"]
        detail = row.get("target_detail")
        require(detail is None or text(detail), "invalid detail identifier")
        checks += 1
        if target not in drawings:
            emit("drawing_reference_unresolved", "FLAG" if complete else "UNKNOWN",
                 [row], target=target, scope_complete=complete)
        elif detail is not None and detail not in drawings[target]["details"]:
            known = drawings[target]["detail_inventory_complete"]
            emit("detail_reference_unresolved", "FLAG" if known else "UNKNOWN",
                 [row, {"drawing_id":target, "locator":drawings[target]["locator"]}],
                 target=target, detail=detail, scope_complete=known)

    for row in observations:
        fields(row, ("object_id", "attribute", "basis", "unit", "drawing_id", "locator"))
        require(row["drawing_id"] in drawings, "observation source not in snapshot")
        value = value_of(row)
        groups[(row["object_id"],row["attribute"],row["basis"])].append((row,value))

    for (object_id, attribute, basis), pairs in sorted(groups.items()):
        if len({r["drawing_id"] for r,_ in pairs}) < 2:
            continue
        checks += 1
        evidence = [r for r,_ in pairs]
        units = {(r["unit"],r["value_type"]) for r,_ in pairs}
        if len(units) != 1:
            emit("observation_basis_unresolved", "UNKNOWN", evidence,
                 object_id=object_id, attribute=attribute, basis=basis)
        elif len({v for _,v in pairs}) > 1:
            emit("cross_drawing_value_difference", "FLAG", evidence,
                 object_id=object_id, attribute=attribute, basis=basis)

    checks += review_coordination(package, drawings, emit)
    state = ("FLAG" if any(f["screening_status"]=="FLAG" for f in findings)
             else "UNKNOWN" if not complete or not checks or findings
             else "NO_FLAG")
    return {"snapshot_id":package["snapshot_id"], "screening_status":state,
            "compliance_status":"UNKNOWN", "declared_inventory_complete":complete,
            "checks_executed":checks, "finding_count":len(findings),
            "findings":findings,
            "scope":"declared inventory, explicit references, comparable observations and registered envelopes only"}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Screen a normalized drawing package JSON")
    parser.add_argument("input", type=Path)
    args = parser.parse_args(argv)
    try:
        require(args.input.stat().st_size <= 2*1024*1024, "package too large")
        result = review_package(json.loads(args.input.read_text(encoding="utf-8")))
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return {"FLAG":1,"UNKNOWN":2,"NO_FLAG":0}[result["screening_status"]]
    except (OSError, ValueError, TypeError) as exc:
        print(json.dumps({"screening_status":"UNKNOWN","compliance_status":"UNKNOWN",
                          "reason":str(exc)},ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
