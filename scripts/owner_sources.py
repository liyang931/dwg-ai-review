"""Bound, read-only inputs for the owner-side cross-check. No DWG conversion."""
from __future__ import annotations

import hashlib
import io
import json
import re
import unicodedata
import warnings
import zipfile
from collections import Counter
from decimal import Decimal
from pathlib import Path, PureWindowsPath

CASE_LIMIT = 64 * 1024
CAD_LIMIT = 8 * 1024 * 1024
XLSX_LIMIT = 8 * 1024 * 1024
MAX_FINDINGS = 160
KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+:/-]{0,79}\Z")
DIGEST = re.compile(r"[a-f0-9]{64}\Z")
NUM = re.compile(r"[+-]?(?:[0-9]{1,14}(?:\.[0-9]{0,8})?|\.[0-9]{1,8})\Z")
LABEL = re.compile(
    r"(?P<object>[A-Za-z0-9][A-Za-z0-9_.+/-]{0,79})\s*\|\s*"
    r"(?P<field>额定输入功率|制冷量|排气量|排风量|设计数量)\s*[=:]\s*"
    r"(?P<value>[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*(?P<unit>\S{1,16})\Z"
)
FIELDS = {"额定输入功率": ("input_power", "power"), "制冷量": ("cooling_capacity", "power"),
          "排气量": ("compressed_air_delivery", "flow"), "排风量": ("ventilation_flow", "flow"),
          "设计数量": ("design_quantity", None)}
SUPPLY = {"总包供装": "supply_install", "甲供总包装": "install_only", "不在本包": "excluded",
          "已含其他项": "included"}
# unit synonym -> (dimension, scale, display unit). 台/套/樘 are not interchangeable.
UNITS = {
    "w": ("power", "1", "W"), "kw": ("power", "1000", "W"),
    "m3/min": ("flow", "1", "m³/min"), "m3/h": ("flow", "0.01666666666666666666666666667", "m³/min"),
    "m": ("length", "1", "m"), "mm": ("length", "0.001", "m"), "cm": ("length", "0.01", "m"),
    "m2": ("area", "1", "㎡"), "mm2": ("area", "0.000001", "㎡"),
    "m3": ("volume", "1", "m³"), "台": ("equipment", "1", "台"), "套": ("kit", "1", "套"),
    "樘": ("door", "1", "樘"), "个": ("item", "1", "个"), "项": ("lump_sum", "1", "项"),
}
BASES = {"设计标注": "stated_design_quantity", "独立设备计数": "unique_plan_equipment"}
HEADERS = {
    "object": {"对象编号", "设备编号", "object id"},
    "scope": {"部位编号", "范围编号", "scope id"},
    "unit": {"单位", "计量单位", "unit"},
    "quantity": {"工程量", "数量", "quantity"},
    "basis": {"数量口径", "计量口径", "measurement basis"},
    "supply": {"供装范围", "供装界面", "supply scope"},
    "feature": {"项目特征", "项目特征描述", "project feature"},
}


class InputError(ValueError):
    pass


def checked(condition, code):
    if not condition:
        raise InputError(code)


def norm(value):
    checked(isinstance(value, str) and 0 < len(value) <= 512, "invalid_text")
    result = unicodedata.normalize("NFKC", value).strip()
    checked(result and not any(unicodedata.category(c) in {"Cc", "Cs", "Cf"}
                               or c == "\ufffd" for c in result), "invalid_text")
    return result


def key(value):
    value = norm(value).upper()
    checked(KEY.fullmatch(value), "invalid_identifier")
    return value


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(value):
    checked(isinstance(value, str) and DIGEST.fullmatch(value), "invalid_sha256")
    return value


def json_exact(raw):
    def unique(pairs):
        result = {}
        for k, v in pairs:
            checked(k not in result, "duplicate_json_key")
            result[k] = v
        return result

    def bad_constant(value):
        raise InputError("invalid_json_number")

    try:
        return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique, parse_constant=bad_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise InputError("invalid_json") from exc


def local_bytes(root, relative, suffixes, limit, *, size_reason="input_not_regular_or_too_large"):
    checked(isinstance(relative, str) and 0 < len(relative) <= 250 and
            "\x00" not in relative and not PureWindowsPath(relative).anchor and
            ":" not in relative and "\\" not in relative, "input_path_not_relative")
    posix = Path(relative)
    checked(not posix.is_absolute() and ".." not in posix.parts and
            posix.suffix.lower() in suffixes, "unexpected_input_path_or_type")
    try:
        p = (root / posix).resolve(strict=True)
        checked(p.is_relative_to(root), "input_outside_project")
        checked(p.is_file(), "input_not_regular_or_too_large")
        checked(p.stat().st_size <= limit, size_reason)
        with p.open("rb") as stream:
            raw = stream.read(limit + 1)
        checked(len(raw) <= limit, "input_too_large" if size_reason=="input_not_regular_or_too_large" else size_reason)
        return raw
    except (OSError, RuntimeError) as exc:
        raise InputError("input_unavailable_in_project") from exc


def number(value):
    checked(isinstance(value, (str, int, float)) and type(value) is not bool,
            "invalid_number")
    text = norm(str(value))
    checked(NUM.fullmatch(text), "invalid_number")
    return Decimal(text)


def canonical(value, unit, expected=None):
    amount = number(value)
    spelled = norm(unit).replace(" ", "")
    raw = spelled.casefold()
    # Convert volumetric flow via integer seconds; preserve exact equivalence.
    if raw in {"m3/min", "m3/h", "m3/s"}:
        unit_factor = {"m3/min": 60, "m3/h": 1, "m3/s": 3600}[raw]
        spec = ("flow", str(unit_factor), "m³/h")
    elif spelled in {"MW", "mW"}:
        spec = ("power", "1000000" if spelled == "MW" else "0.001", "W")
    else:
        spec = UNITS.get(raw)
    checked(spec is not None, "unsupported_unit")
    dimension, scale, display = spec
    checked(expected is None or dimension == expected, "unit_not_valid_for_field")
    checked(amount >= 0 and (dimension not in {"equipment", "kit", "door", "item"} or
                             amount == amount.to_integral_value()), "quantity_not_valid")
    return amount * Decimal(scale), dimension, display


def _evidence(ent, desc, path_sha, xyz, method, raw):
    handle = ent.dxf.get("handle")
    checked(isinstance(handle, str) and re.fullmatch("[0-9A-Fa-f]{1,16}", handle),
            "entity_handle_not_resolved")
    return {"file": desc["file"], "sha256": path_sha, "drawing": desc["drawing"],
            "revision": desc["revision"], "scope": desc["scope"], "floor": desc["floor"],
            "axes": desc["axes"], "layout": desc["layout"], "handle": handle, "insert_path": [],
            "xy": [round(float(xyz[0]), 4), round(float(xyz[1]), 4)],
            "layer": ent.dxf.layer, "raw": raw, "method": method}


def _xref_issues(doc, layout):
    # Only INSERTs reachable from the registered drawing space can contribute
    # an XREF. An unused block definition is not evidence of a dependency.
    issues = set()
    spaces = [layout]
    if layout.name.casefold() != "model" and any(e.dxftype() == "VIEWPORT" for e in layout):
        # An active viewport can project modelspace; do not infer which xref
        # it clips out without independent viewport geometry.
        spaces.append(doc.modelspace())
    visited = set()
    while spaces:
        for entity in spaces.pop():
            if entity.dxftype() != "INSERT":
                continue
            name = entity.dxf.name
            lookup = name.casefold()
            if lookup in visited:
                continue
            visited.add(lookup)
            block = doc.blocks.get(name)
            if block is None:
                issues.add("dangling_block_reference_pending")
            elif block.block.is_xref or block.block.is_xref_overlay:
                issues.add("drawing_has_xref_dependency")
            else:
                spaces.append(block)
    return issues


def read_cad(desc, root, *, scan_parameters, scan_quantities):
    """Read explicit DXF labels or unique top-level INSERT IDs, never proxies as zero."""
    issues = set()
    result = {"facts": [], "issues": []}
    try:
        raw = local_bytes(root, desc["file"], {".dxf", ".dwg"}, CAD_LIMIT)
        path_sha = sha(raw)
        result["sha256"] = path_sha
        checked(path_sha == desc["sha256"], "drawing_hash_mismatch")
        checked(desc["file"].lower().endswith(".dxf"), "native_dwg_semantics_pending")
        checked(not raw.startswith(b"AutoCAD Binary DXF"), "binary_dxf_pending")
        import ezdxf
        from ezdxf.entities import DXFTagStorage
        from ezdxf.filemanagement import dxf_stream_info
        info = dxf_stream_info(io.StringIO(raw.decode("latin-1")))
        doc = ezdxf.read(io.StringIO(raw.decode(info.encoding, errors="strict")))
        layout = doc.layouts.get(desc["layout"])
        layer_name = desc["layer"].casefold()
        layers = {e.dxf.name.casefold(): e for e in doc.layers}
        layer = layers.get(layer_name)
        checked(layer is not None and layer.is_on() and not layer.is_frozen(),
                "registered_layer_unavailable_or_hidden")
        checked(len(layout) <= 25_000 and len(doc.entitydb) <= 50_000,
                "drawing_entity_budget_exceeded")
        # Pending for this registered drawing/scope if any unsupported source might be involved.
        # No fallback to explodes or an apparently legible proxy.
        issues.update(_xref_issues(doc, layout))
        if any(isinstance(e, DXFTagStorage) or e.dxftype().startswith(("TCH", "ACAD_PROXY", "AEC"))
               for e in doc.entitydb.values() if e.is_alive):
            issues.add("opaque_entities_not_resolved")
        if any("TCH" in cls.dxf.name.upper() or "PROXY" in cls.dxf.name.upper()
               or cls.dxf.name.upper().startswith("AEC") for cls in doc.classes):
            issues.add("custom_class_semantics_not_resolved")
        entities = [e for e in layout if getattr(e.dxf, "layer", "").casefold() == layer_name]
        records, instances = [], []
        seen_instances: set[str] = set()
        for ent in entities:
            if ent.dxf.get("invisible", 0):
                issues.add("hidden_entity_on_registered_layer")
                continue
            kind = ent.dxftype()
            if kind in {"TEXT", "MTEXT"}:
                msg = ent.plain_text() if kind == "MTEXT" else ent.dxf.text
                try:
                    clean = norm(msg)
                except InputError:
                    issues.add("unreadable_label_on_registered_layer")
                    continue
                match = LABEL.fullmatch(clean)
                if not match:
                    if "|" in clean or any(field in clean for field in FIELDS):
                        issues.add("unrecognized_structured_label")
                    continue
                m = match.groupdict()
                prop, dimension = FIELDS[m["field"]]
                if (prop == "design_quantity" and not scan_quantities) or (
                        prop != "design_quantity" and not scan_parameters):
                    continue
                evidence = _evidence(ent, desc, path_sha, ent.dxf.insert, "explicit_dxf_label", msg)
                try:
                    amount, cat, unit = canonical(m["value"], m["unit"], dimension)
                except InputError as exc:
                    if prop == "design_quantity":
                        issues.add(str(exc))
                    records.append({"key": key(m["object"]), "property": prop, "scope": desc["scope"],
                                    "basis": "stated_design_quantity", "evidence": [evidence],
                                    "error": str(exc)})
                    continue
                records.append({"key": key(m["object"]), "property": prop, "scope": desc["scope"],
                                "basis": "stated_design_quantity", "evidence": [evidence],
                                "canonical": amount, "dimension": cat, "unit": unit})
            elif kind == "INSERT" and scan_quantities:
                if ent.dxf.name != desc.get("equipment_block"):
                    # Other drawn inserts are not counted; an inventory layer should be dedicated.
                    issues.add("unclassified_insert_on_registered_layer")
                    continue
                if (ent.mcount != 1 or ent.has_extension_dict or
                        any(a.dxftype() == "INSERT" for a in ent.block())):
                    issues.add("nested_array_or_clipped_insert_pending")
                    continue
                attrs = [(a.dxf.tag.upper(), a.dxf.text) for a in ent.attribs]
                counts = Counter(t for t, _ in attrs)
                required = {"AUDIT_ITEM", "AUDIT_INSTANCE"}
                if not required.issubset(counts) or any(counts[k] != 1 for k in required):
                    issues.add("ambiguous_equipment_identity")
                    continue
                data = dict(attrs)
                try:
                    group = key(data["AUDIT_ITEM"])
                    instance = key(data["AUDIT_INSTANCE"])
                except InputError as exc:
                    issues.add(str(exc))
                    continue
                if instance in seen_instances:
                    issues.add("same_equipment_instance_repeated")
                seen_instances.add(instance)
                evidence = _evidence(ent, desc, path_sha, ent.dxf.insert,
                                     "unique_top_level_equipment_insert",
                                     {"item": data["AUDIT_ITEM"], "instance": data["AUDIT_INSTANCE"]})
                instances.append((group, evidence))
        if scan_quantities:
            for group in sorted({g for g, _ in instances}):
                group_records = [e for g, e in instances if g == group]
                records.append({"key": group, "property": "design_quantity", "scope": desc["scope"],
                                "basis": "unique_plan_equipment", "dimension": "equipment", "unit": "台",
                                "canonical": Decimal(len(group_records)), "evidence": group_records})
        checked(len(records) <= 90 and len(instances) <= 120, "recognized_fact_budget_exceeded")
        result["facts"] = records
    except InputError as exc:
        issues.add(str(exc))
    except ImportError:
        issues.add("ezdxf_unavailable")
    except (ArithmeticError, AttributeError, KeyError, LookupError, OSError, TypeError, ValueError,
            UnicodeError, RuntimeError, RecursionError):
        issues.add("dxf_not_readable_or_unsupported")
    except Exception:
        # ezdxf's document/version/structure errors are library-specific; raw data is never logged.
        issues.add("dxf_not_readable_or_unsupported")
    result["issues"] = sorted(issues)
    return result


def read_xlsx(root, cfg):
    """Use original cell values, never formula results. Closed-world only for admitted sheets/rows."""
    out = {"rows": [], "issues": [], "unread_rows": []}
    warnings_found = set()
    try:
        raw = local_bytes(root, cfg["file"], {".xlsx"}, XLSX_LIMIT)
        path_sha = sha(raw)
        out["sha256"] = path_sha
        checked(path_sha == cfg["sha256"], "boq_hash_mismatch")
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            items = z.infolist()
            names = [i.filename for i in items]
            checked(len(items) <= 500 and len(set(names)) == len(names) and
                    sum(i.file_size for i in items) <= 30 * 1024 * 1024 and
                    not any(n.startswith("xl/externalLinks/") or "vbaProject" in n for n in names),
                    "xlsx_archive_budget_or_link_pending")
        from openpyxl import load_workbook
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            book = load_workbook(io.BytesIO(raw), data_only=False, read_only=False, keep_links=False)
        try:
            if set(book.sheetnames) != set(cfg["sheets"]):
                warnings_found.add("workbook_has_unadmitted_sheets")
            for sheet in cfg["sheets"]:
                if sheet not in book.sheetnames:
                    warnings_found.add("registered_boq_sheet_missing")
                    continue
                ws = book[sheet]
                if ws.sheet_state != "visible":
                    warnings_found.add("hidden_boq_sheet_pending")
                    continue
                if ws.max_row > 1_000 or ws.max_column > 40:
                    warnings_found.add("xlsx_sheet_budget_exceeded")
                    continue
                header = cfg["header_row"]
                column = {}
                for cell in ws[header]:
                    if not isinstance(cell.value, str) or cell.data_type == "f":
                        continue
                    try:
                        h = norm(cell.value).casefold()
                    except InputError:
                        continue
                    for semantic, aliases in HEADERS.items():
                        if h not in aliases:
                            continue
                        if semantic in column:
                            warnings_found.add("duplicate_boq_header")
                            column[semantic] = None
                        else:
                            column[semantic] = cell.column
                if set(column) != set(HEADERS) or not all(column.values()):
                    warnings_found.add("boq_required_columns_pending")
                    continue
                if any(w.min_row <= ws.max_row and w.max_row >= header and
                       any(w.min_col <= c <= w.max_col for c in column.values())
                       for w in ws.merged_cells.ranges):
                    warnings_found.add("merged_boq_fields_pending")
                other_columns = sorted(set(range(1, ws.max_column + 1)) - set(column.values()))
                for n in range(header + 1, ws.max_row + 1):
                    cells = {k: ws.cell(n, col) for k, col in column.items()}
                    other = [cell.coordinate for col in other_columns
                             if (cell := ws.cell(n, col)).value not in (None, "")]
                    source = {"file": cfg["file"], "sha256": path_sha, "sheet": sheet, "row": n,
                              "cells": {k: c.coordinate for k, c in cells.items()}}
                    if other:
                        source["unmodeled_cells"] = other
                    if all(c.value in (None, "") for c in cells.values()):
                        if other:
                            reason = "unmapped_boq_row_fields_pending"
                            warnings_found.add(reason)
                            out["unread_rows"].append({**source, "reason": reason})
                        continue
                    err = None
                    try:
                        checked(not ws.row_dimensions[n].hidden, "hidden_boq_row_pending")
                        checked(all(c.data_type not in {"f", "e"} for c in cells.values()),
                                "formula_or_error_cell_pending")
                        item, scope = key(cells["object"].value), key(cells["scope"].value)
                        unit_raw = norm(cells["unit"].value)
                        amount, dimension, unit = canonical(cells["quantity"].value, unit_raw)
                        qty_basis = BASES.get(norm(cells["basis"].value))
                        checked(qty_basis is not None, "boq_basis_unrecognized")
                        supply = SUPPLY.get(norm(cells["supply"].value))
                        checked(supply is not None, "boq_supply_scope_unresolved")
                        feature = norm(cells["feature"].value)
                        out["rows"].append({"key": item, "scope": scope, "basis": qty_basis,
                                            "canonical": amount, "dimension": dimension,
                                            "unit": unit, "source": {**source, "object": item,
                                                "scope": scope, "raw_unit": unit_raw,
                                                "raw_quantity": str(cells["quantity"].value),
                                                "supply": supply, "feature": feature}})
                    except InputError as exc:
                        err = str(exc)
                    if err:
                        warnings_found.add(err)
                        out["unread_rows"].append({**source, "reason": err})
        finally:
            book.close()
        checked(len(out["rows"]) <= 140, "boq_audit_item_budget_exceeded")
    except InputError as exc:
        warnings_found.add(str(exc))
    except ImportError:
        warnings_found.add("openpyxl_unavailable")
    except Exception:
        warnings_found.add("boq_xlsx_not_readable_or_unsupported")
    out["issues"] = sorted(warnings_found)
    return out
